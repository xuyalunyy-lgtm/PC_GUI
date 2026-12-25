"""Transactional headless export, including board scaffolds and candidate compilation."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import sys
from pathlib import Path

from application.firmware_delivery import publish_firmware_delivery
from domain.generation import resolve_generation_target
from domain.generator_versions import parse_api_version
from domain.project import normalize_project, validate_spec
from infrastructure.project_assets import ProjectAssets


def _absolute(path: Path) -> Path:
    return Path(os.path.abspath(path))


def publish_cli_project(args: argparse.Namespace, *, generate, set_property, verify) -> int:
    from application.project_changes import ChangeRejected, apply_change, plan_change
    from application.project_export import prepare_export
    from application.document_lifecycle import canonical_dsl_text
    from application.editor_core import ProjectDocument
    from infrastructure.publication import file_digest, publish_files, recover_publication
    from application.project_diagnostics import has_errors

    # Normalise lexically like prepare_export (os.path.abspath folds '..'), but
    # never resolve(): publication rejects reparse points rather than silently
    # following them into a different output tree.
    document_path, output = _absolute(args.spec), _absolute(args.output)
    recover_publication(document=document_path, output=output)
    raw = document_path.read_bytes()
    base_digest = hashlib.sha256(raw).hexdigest()
    original = json.loads(raw.decode("utf-8-sig"))  # BOM accepted; base_digest covers the raw bytes
    validate_spec(original)
    document = ProjectDocument(original)
    tuning = args.command == "tune"
    candidate = copy.deepcopy(original) if tuning else original
    if tuning:
        for change in args.changes:
            set_property(candidate, change)

    resources = ProjectAssets(document_path.parent / "images")
    board = getattr(args, "board_target", None)
    checked = getattr(args, "compile_check", False)
    if board:
        candidate = {**candidate, "board_target": board}
    if checked or board:
        if candidate.get("framework") != "lvgl":
            raise ValueError("板级工程与 clang 预检需要 LVGL 工程")
        requested_api = candidate.get("generator_api_version")
        if requested_api is not None and parse_api_version(requested_api) == 1:
            raise ValueError("板级工程与 clang 预检需要生成器 API v2 或更高版本")
        if resolve_generation_target(candidate) == 1:
            # A checked legacy export targets its existing SDK without migrating the file.
            candidate = {**candidate, "generator_api_version": 2}
    plan = plan_change(document, candidate, resources=resources,
                       missing_asset_level="error" if args.strict or checked else "warning")
    for issue in plan.issues:
        stream = sys.stderr if issue.level == "error" else sys.stdout
        print(f"{issue.level}: {issue.message}", file=stream)
    if has_errors(plan.issues):
        return 1
    transaction = apply_change(document, plan)
    spec = document.spec

    def guard() -> None:
        if file_digest(document_path) != base_digest:
            raise ChangeRejected(f"input project changed during export: {args.spec}")

    def compile_stage(staging):
        from application.compile_check import CompileCheckError, check_generated_c, compile_scope
        from domain.lvgl_targets import project_target
        conf = output / "lv_conf.h"
        config = conf if conf.is_file() else None
        scope = compile_scope(project_target(spec).release, config)
        print(scope["summary"], file=sys.stderr)
        try:
            check_generated_c(staging, normalize_project(spec, copy_data=False), config=config)
        except CompileCheckError as exc:
            for issue in exc.issues:
                print(f"{issue['message']} [{issue['dsl_path']}]", file=sys.stderr)
            raise
        return scope

    with prepare_export(output, spec, emit=lambda staging: generate(spec, staging, preserve=True, resources=resources),
                        verify=verify, compile_check=compile_stage if checked else None) as prepared:
        if document_path in prepared.files or document_path in prepared.paths:
            raise ChangeRejected(f"generated output overlaps the input project: {args.spec}")
        files = dict(prepared.files)
        if tuning and transaction is not None:
            files[document_path] = (base_digest, canonical_dsl_text(spec).encode("utf-8"))
        # Everything that can fail happens before publishing: a published export reports success.
        written = [args.output / path.relative_to(output) for path in prepared.paths]
        publish_files(files, document=document_path, output=output, guard=guard)
        if not tuning:
            delivery = publish_firmware_delivery(output, prepared)
            if "delivery_error" in delivery:
                print("warning: 完整导出已完成，复制目录未更新：" + delivery["delivery_error"], file=sys.stderr)
            elif "delivery_path" in delivery:
                print("固件复制目录 " + delivery["delivery_path"], file=sys.stderr)
        for path in written:
            print(path)
    return 0


def migrate_cli_assets(args: argparse.Namespace) -> int:
    from application.project_assets import legacy_candidates, migrate_legacy_assets
    from infrastructure.publication import recover_publication

    document_path = _absolute(args.spec)
    if args.apply:
        recover_publication(document=document_path)
    spec = json.loads(document_path.read_text(encoding="utf-8-sig"))
    validate_spec(spec)
    resources = ProjectAssets(document_path.parent / "images")
    candidates = legacy_candidates(spec, resources)
    for row in candidates:
        print(f"{row['source']} -> images/{row['asset']}")
    if args.apply and candidates:
        migrate_legacy_assets(spec, resources, candidates)
    return 0
