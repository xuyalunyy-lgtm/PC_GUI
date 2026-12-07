"""Plan project edits against one immutable document revision, then commit once."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path

from codegen.issues import GenerationIssue
from domain.project import validate_spec
from application.dsl_patch import apply_ops, diff_docs
from application.editor_core import ProjectDocument
from infrastructure.project_assets import ProjectAssets
from application.project_diagnostics import diagnose_project, has_errors


class ChangeRejected(ValueError):
    """A change failed preflight or is no longer based on the current project."""


@dataclass(frozen=True, eq=False)
class ChangePlan:
    document: ProjectDocument
    base_revision: int
    issues: tuple[GenerationIssue, ...]
    _baseline: dict = field(repr=False)
    _operations: list[dict] = field(repr=False)
    _candidate: dict | None = field(default=None, repr=False)

    @property
    def candidate(self) -> dict:
        """Return a detached snapshot; callers cannot edit the approved plan."""
        snapshot = self._candidate
        if snapshot is None:
            snapshot = apply_ops(self._baseline, self._operations)
        return deepcopy(snapshot)

    @property
    def operations(self) -> list[dict]:
        return deepcopy(self._operations)


def plan_change(
    document: ProjectDocument,
    candidate: dict,
    *,
    resources: ProjectAssets | None = None,
    image_dir: Path | None = None,
    missing_asset_level: str = "error",
) -> ChangePlan:
    """Diff and diagnose a detached edit without mutating either input."""
    baseline, revision = document.spec, document.revision
    snapshot = deepcopy(candidate)
    operations = diff_docs(baseline, snapshot)
    issues: list[GenerationIssue] = []
    try:
        issues = diagnose_project(
            snapshot, resources=resources, image_dir=image_dir, revision=revision, missing_asset_level=missing_asset_level,
        )
        if not has_errors(issues):
            # Some structural errors are deferred to richer diagnostic checks.
            # Do not approve a plan if a deferred error went unreported.
            validate_spec(snapshot)
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        issues.append(GenerationIssue("error", "validate", "structure.invalid", str(exc), revision=revision))
    return ChangePlan(document, revision, tuple(issues), baseline, operations, snapshot)


def plan_prevalidated_change(
    document: ProjectDocument,
    operations: list[dict],
    *,
    base_revision: int | None = None,
) -> ChangePlan:
    """Capture already validated GUI patches without walking the project."""
    revision = document.revision if base_revision is None else base_revision
    return ChangePlan(document, revision, (), document.spec, deepcopy(operations))


def apply_change(document: ProjectDocument, plan: ChangePlan, *, change_set: dict | None = None) -> dict | None:
    """Reject conflicting/invalid plans; only a nonempty patch advances revision."""
    if plan.document is not document:
        raise ChangeRejected("change plan belongs to a different project document")
    if plan.base_revision != document.revision or plan._baseline is not document.spec:
        raise ChangeRejected("change plan is stale: the project revision has changed")
    for issue in plan.issues:
        if issue.level == "error":
            raise ChangeRejected(issue.message)
    if not plan._operations:
        return None
    return document.transact(plan.operations, change_set=change_set)
