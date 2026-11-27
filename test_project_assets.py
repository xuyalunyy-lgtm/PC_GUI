from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from application.project_assets import legacy_candidates, migrate_legacy_assets, portable_asset_intents
from infrastructure import publication
from infrastructure.paths import BUNDLED_IMAGE_DIR, RESOURCE_ROOT
from infrastructure.project_assets import AssetConflict, ProjectAssets, builtin_asset_names, iter_asset_refs


def _spec(*names: str, component: str | None = None) -> dict:
    return {
        "pages": [{"name": "main", "widgets": [
            {"id": f"image{i}", "type": "image", "asset": name} for i, name in enumerate(names)
        ]}],
        "components": [{"name": "card", "widgets": [
            {"id": "cover", "type": "image", "asset": component}
        ]}] if component else [],
    }


class ProjectAssetTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        registry = patch.object(publication, "_registry_path", return_value=self.root / "registry")
        registry.start()
        self.addCleanup(registry.stop)

    def put(self, relative: str, data: bytes) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def project(self, name: str) -> ProjectAssets:
        return ProjectAssets(self.root / name / "images", bundled_dir=None, legacy_dir=None)

    def publish(self, intents, document: Path, data: bytes) -> None:
        intents[document] = publication.file_digest(document), data
        intents.publish(document=document, output=document.parent / "images")

    def test_exact_package_inventory_distinguishes_builtins_when_shared_root_is_same(self) -> None:
        names = builtin_asset_names(RESOURCE_ROOT / "examples")
        self.assertTrue({"gif.gif", "demo.gif", "placeholder.png"} <= names)
        shared = self.root / "shared"
        packaged = self.put("shared/gif.gif", b"builtin")
        private = self.put("shared/only-legacy.png", b"not packaged")
        resources = ProjectAssets(bundled_dir=shared, legacy_dir=shared, builtin_names=names)
        self.assertEqual(resources.resolve("gif.gif"), packaged)
        self.assertIsNone(resources.legacy_source("gif.gif"))
        self.assertIsNone(resources.resolve("only-legacy.png"))
        self.assertEqual(resources.legacy_source("only-legacy.png"), private)

    def test_contexts_resolve_same_nested_name_independently_of_cwd(self) -> None:
        relative = "子目录/图 #%.png"
        for name in ("first", "second", "third"):
            self.put(f"{name}/images/{relative}", name.encode())
        first, second = self.project("first"), self.project("second")
        original = Path.cwd()
        os.chdir(self.root / "third")
        try:
            self.assertEqual(first.resolve(relative.replace("/", "\\")).read_bytes(), b"first")
            self.assertEqual(second.resolve(relative).read_bytes(), b"second")
            self.assertIsNone(self.project("missing").resolve(relative))
            self.assertIsNone(ProjectAssets(bundled_dir=None, legacy_dir=None).resolve("images/" + relative))
        finally:
            os.chdir(original)
        self.assertNotEqual(first.token, second.token)
        self.assertEqual(first.wire_name(relative), f"{first.token}/{relative}")
        self.assertEqual(first.url(relative), f"/assets/project/{first.token}/%E5%AD%90%E7%9B%AE%E5%BD%95/%E5%9B%BE%20%23%25.png")

    def test_unsafe_names_and_case_aliases_never_resolve_or_target(self) -> None:
        self.put("project/images/Nested/Logo.png", b"image")
        resources = self.project("project")
        for name in ("../Logo.png", "Nested/../Logo.png", "Nested//Logo.png", "./Logo.png",
                     "/Logo.png", r"C:\Logo.png", "C:Logo.png", r"\\host\share\Logo.png",
                     "Logo.png:alternate", "Logo.png.", "Logo.png ", "NUL.png", "Nested/ALIAS~1.png",
                     ".agent-gui-publication-fake/Logo.png"):
            with self.subTest(name=name):
                self.assertIsNone(resources.resolve(name))
                with self.assertRaises(ValueError):
                    resources.target(name)
        for name in ("nested/Logo.png", "Nested/logo.png"):
            with self.subTest(name=name), self.assertRaises(AssetConflict):
                resources.resolve(name)
        self.assertEqual(resources.resolve("Nested/Logo.png").read_bytes(), b"image")

    def test_path_rejects_a_traversed_junction_or_symlink_including_root(self) -> None:
        outside = self.put("outside/Logo.png", b"outside").parent
        image_dir = self.root / "project" / "images"
        image_dir.mkdir(parents=True)
        link = image_dir / "linked"
        if os.name == "nt":
            subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(outside)],
                           check=True, capture_output=True)
            self.addCleanup(link.rmdir)
        else:
            link.symlink_to(outside, target_is_directory=True)
            self.addCleanup(link.unlink)
        nested = self.project("project")
        rooted = ProjectAssets(link, bundled_dir=None, legacy_dir=None)
        for resources, name in ((nested, "linked/Logo.png"), (rooted, "Logo.png")):
            with self.subTest(name=name):
                with self.assertRaises(AssetConflict):
                    resources.resolve(name)
                with self.assertRaises(AssetConflict):
                    resources.target(name)
                with self.assertRaises(AssetConflict):
                    resources.target(name.removesuffix("Logo.png") + "new.png")
        self.assertEqual((outside / "Logo.png").read_bytes(), b"outside")

    def test_save_as_copies_actual_refs_and_components_without_converting_gif(self) -> None:
        gif = (BUNDLED_IMAGE_DIR / "demo.gif").read_bytes()
        image = self.put("old/images/嵌套/frame.gif", gif)
        self.put("old/images/unused.png", b"unused")
        cover = self.put("bundle/cover.png", b"bundled cover")
        previous = self.put("副本/images/preserve.png", b"not referenced")
        resources = ProjectAssets(image.parents[1], bundled_dir=cover.parent, legacy_dir=None, builtin_names={"cover.png"})
        target = self.project("副本")
        document = self.root / "副本" / "project.json"
        spec = _spec(r"嵌套\frame.gif", "嵌套/frame.gif", component="cover.png")
        self.assertEqual(list(iter_asset_refs(spec))[-1], ("component:card", "cover", "cover.png"))
        intents = portable_asset_intents(spec, resources, target)
        self.assertEqual(set(intents), {target.target("嵌套/frame.gif"), target.target("cover.png")})
        self.publish(intents, document, b"new project DSL")
        shutil.rmtree(image.parents[2])
        shutil.rmtree(cover.parent)
        self.assertEqual(target.resolve("嵌套/frame.gif").read_bytes(), gif)
        self.assertEqual(target.resolve("cover.png").read_bytes(), b"bundled cover")
        self.assertEqual(previous.read_bytes(), b"not referenced")
        self.assertFalse(target.target("unused.png").exists())
        self.assertEqual(document.read_bytes(), b"new project DSL")

    def test_preflight_reports_component_conflicts_without_copying_other_refs(self) -> None:
        self.put("old/images/ok.png", b"original")
        source, target = self.project("old"), self.project("new")
        spec = _spec("ok.png", component="cover.png")
        with self.assertRaisesRegex(AssetConflict, r"component:card\.cover\.asset: .*cover\.png"):
            portable_asset_intents(spec, source, target)
        self.assertFalse(target.image_dir.exists())
        self.put("old/images/cover.png", b"source-side cover")
        destination = self.put("new/images/cover.png", b"destination-side cover")
        with self.assertRaisesRegex(AssetConflict, r"component:card\.cover\.asset: .*cover\.png"):
            portable_asset_intents(spec, source, target)
        self.assertFalse(target.target("ok.png").exists())
        self.assertEqual(destination.read_bytes(), b"destination-side cover")

    def test_save_as_rejects_new_local_override_of_prepared_builtin(self) -> None:
        builtin = self.put("bundle/cover.png", b"packaged image")
        source = ProjectAssets(self.root / "old/images", bundled_dir=builtin.parent,
                               legacy_dir=None, builtin_names={"cover.png"})
        target = self.project("copy")
        document = self.put("copy/project.json", b"old destination")
        prepared = portable_asset_intents(_spec("cover.png"), source, target)
        override = self.put("old/images/cover.png", b"project override")
        with self.assertRaises(AssetConflict):
            self.publish(prepared, document, b"new destination")
        self.assertEqual(document.read_bytes(), b"old destination")
        self.assertIsNone(target.resolve("cover.png"))
        self.assertEqual(override.read_bytes(), b"project override")

    def test_save_preflights_case_collisions_between_project_and_builtin_names(self) -> None:
        self.put("old/images/pictures/photo.png", b"project bytes")
        builtin = self.put("bundle/PICTURES/demo.gif", b"builtin bytes")
        source = ProjectAssets(self.project("old").image_dir, bundled_dir=builtin.parents[1],
                               legacy_dir=None, builtin_names={"PICTURES/demo.gif"})
        target = self.project("new")
        spec = _spec("pictures/photo.png", component="PICTURES/demo.gif")
        with self.assertRaisesRegex(AssetConflict, r"component:card\.cover\.asset: .*PICTURES/demo\.gif"):
            portable_asset_intents(spec, source, target)
        self.assertFalse(target.image_dir.exists())

    def test_prepared_source_byte_changes_never_publish_dsl_or_assets(self) -> None:
        original = self.put("old/images/frame.gif", b"approved bytes")
        source = self.project("old")
        for folder in ("copy", "equal-copy", "old"):
            with self.subTest(folder=folder):
                original.write_bytes(b"approved bytes")
                if folder == "equal-copy":
                    self.put("equal-copy/images/frame.gif", b"approved bytes")
                target = self.project(folder)
                document = self.put(f"{folder}/project.json", b"old DSL")
                intents = portable_asset_intents(_spec("frame.gif"), source, target)
                original.write_bytes(b"changed after prepare")
                with self.assertRaises(publication.PublicationConflict):
                    self.publish(intents, document, b"new DSL")
                self.assertEqual(document.read_bytes(), b"old DSL")
                if folder != "old":
                    dest = target.resolve("frame.gif")
                    self.assertEqual(dest.read_bytes() if dest else None,
                                     b"approved bytes" if folder == "equal-copy" else None)

    def test_check_only_targets_are_not_rewritten(self) -> None:
        self.put("old/images/photo.png", b"same")
        self.put("new/images/photo.png", b"same")
        spec = _spec("photo.png")
        source = self.project("old")
        for folder in ("old", "new"):
            target = self.project(folder)
            document = self.put(f"{folder}/project.json", b"old DSL")
            intents = portable_asset_intents(spec, source, target)
            with patch.object(publication, "_stage", wraps=publication._stage) as stage:
                self.publish(intents, document, b"new DSL")
                self.assertEqual([call.args[0] for call in stage.call_args_list], [b"new DSL"])
            self.assertEqual(target.resolve("photo.png").read_bytes(), b"same")

    def test_streamed_copy_must_match_prepared_digest_even_if_source_is_restored(self) -> None:
        original = self.put("old/images/photo.png", b"approved bytes")
        source, target = self.project("old"), self.project("new")
        document = self.put("new/project.json", b"old DSL")
        intents = portable_asset_intents(_spec("photo.png"), source, target)
        real_stage = publication._stage

        def change_during_copy(path, destination):
            if path != original:
                return real_stage(path, destination)
            original.write_bytes(b"unapproved bytes")
            try:
                return real_stage(path, destination)
            finally:
                original.write_bytes(b"approved bytes")

        with patch.object(publication, "_stage", side_effect=change_during_copy):
            with self.assertRaises(publication.PublicationConflict):
                self.publish(intents, document, b"new DSL")
        self.assertEqual(document.read_bytes(), b"old DSL")
        self.assertIsNone(target.resolve("photo.png"))

    def test_legacy_conflict_requires_explicit_candidate_migration(self) -> None:
        builtin = self.put("bundle/gif.gif", b"builtin")
        private = self.put("shared/gif.gif", b"user gif")
        same = self.put("shared/demo.gif", b"same")
        self.put("bundle/demo.gif", b"same")
        target = self.root / "project" / "images"
        resources = ProjectAssets(target, bundled_dir=builtin.parent, legacy_dir=private.parent,
                                  builtin_names={"gif.gif", "demo.gif"})
        self.assertNotEqual(resources.resolve("demo.gif"), same)
        self.assertIsNone(resources.legacy_source("demo.gif"))
        spec = _spec("gif.gif", "demo.gif", component="gif.gif")
        with self.assertRaisesRegex(AssetConflict, "gif\\.gif"):
            resources.resolve("gif.gif")
        candidates = legacy_candidates(spec, resources)
        self.assertEqual(candidates, [{"asset": "gif.gif", "source": str(private),
                                       "digest": hashlib.sha256(b"user gif").hexdigest(),
                                       "locations": [{"scope": "main", "widget_id": "image0"},
                                                     {"scope": "component:card", "widget_id": "cover"}]}])
        self.assertFalse(target.exists())
        migrate_legacy_assets(spec, resources, candidates)
        self.assertEqual(resources.resolve("gif.gif").read_bytes(), b"user gif")
        self.assertEqual(builtin.read_bytes(), b"builtin")
        self.assertEqual(private.read_bytes(), b"user gif")
        self.assertEqual(legacy_candidates(spec, resources), [])

    def test_migration_checks_all_approvals_before_any_copy_and_preserves_targets(self) -> None:
        old_a = self.put("shared/a.png", b"a")
        old_b = self.put("shared/b.png", b"b")
        rogue = self.put("elsewhere/b.png", b"b")
        resources = ProjectAssets(self.root / "project/images", bundled_dir=None, legacy_dir=old_a.parent)
        spec = _spec("a.png", component="b.png")
        self.assertIsNone(resources.resolve("a.png"))
        approved = legacy_candidates(spec, resources)
        bad_path = [approved[0], {**approved[1], "source": str(rogue)}]
        with self.assertRaisesRegex(AssetConflict, "component:card\\.cover\\.asset"):
            migrate_legacy_assets(spec, resources, bad_path)
        self.assertFalse(resources.image_dir.exists())
        old_b.write_bytes(b"changed")
        with self.assertRaises(AssetConflict):
            migrate_legacy_assets(spec, resources, approved)
        self.assertFalse(resources.image_dir.exists())
        old_b.write_bytes(b"b")
        self.put("project/images/b.png", b"private project data")
        with self.assertRaises(AssetConflict):
            migrate_legacy_assets(spec, resources, approved)
        self.assertIsNone(resources.resolve("a.png"))
        self.assertEqual(resources.resolve("b.png").read_bytes(), b"private project data")

    def test_migration_rolls_back_if_second_file_cannot_be_published(self) -> None:
        first = self.put("shared/a.png", b"legacy a")
        self.put("shared/b.png", b"legacy b")
        resources = ProjectAssets(self.root / "project/images", bundled_dir=None, legacy_dir=first.parent)
        spec = _spec("a.png", "b.png")
        approved = legacy_candidates(spec, resources)
        real_apply = publication._apply

        def fail_second(journal, entry, index, registry):
            if entry.target.name == "b.png":
                raise PermissionError("destination locked")
            real_apply(journal, entry, index, registry)

        with patch.object(publication, "_apply", side_effect=fail_second):
            with self.assertRaisesRegex(PermissionError, "destination locked"):
                migrate_legacy_assets(spec, resources, approved)
        self.assertIsNone(resources.resolve("a.png"))
        self.assertIsNone(resources.resolve("b.png"))
        self.assertEqual(legacy_candidates(spec, resources), approved)

    def test_import_never_shadows_different_builtin_or_project_bytes(self) -> None:
        original = self.put("builtin/demo.gif", b"builtin")
        existing = self.put("project/images/demo_2.gif", b"project file")
        resources = ProjectAssets(existing.parent, bundled_dir=original.parent, legacy_dir=None,
                                  builtin_names={"demo.gif"})
        name = resources.import_image(r"C:\Users\Some Person\DEMO.GIF", b"original upload")
        self.assertEqual(name, "demo_3.gif")
        self.assertEqual(resources.resolve(name).read_bytes(), b"original upload")
        self.assertEqual(resources.import_image("demo.gif", b"original upload"), name)
        self.assertEqual(resources.resolve("demo.gif"), original)
        self.assertEqual(resources.resolve("demo_2.gif").read_bytes(), b"project file")
        self.assertEqual(resources.import_image("demo.gif", b"builtin"), "demo.gif")
        self.assertEqual(resources.resolve("demo.gif"), existing.parent / "demo.gif")
        self.assertEqual(original.read_bytes(), b"builtin")
        self.assertEqual(resources.import_image("CON.png", b"image"), "con_2.png")


if __name__ == "__main__":
    unittest.main()
