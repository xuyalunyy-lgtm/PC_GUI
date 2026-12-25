"""Exercise project image ownership over the real canvas HTTP transport."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path
import tempfile
from threading import Event
import unittest
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener

from PIL import Image

from desktop.canvas_http import CanvasHttpBridge
from infrastructure.project_assets import ProjectAssets


class ProjectAssetTransportTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        web = self.root / "web"
        web.mkdir()
        self.bridge = CanvasHttpBridge(web)
        self.origin = self.bridge.start().rstrip("/")
        self.addCleanup(self.bridge.stop)
        self.opener = build_opener(ProxyHandler({}))

    def fetch(self, route: str) -> tuple[int, str, bytes]:
        try:
            response = self.opener.open(self.origin + route, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            return response.status, response.headers.get_content_type(), response.read()

    @staticmethod
    def png(path: Path, color: str) -> bytes:
        path.parent.mkdir(parents=True, exist_ok=True)
        with Image.new("RGB", (2, 2), color) as image:
            image.save(path)
        return path.read_bytes()

    def test_switch_rejects_old_urls_and_preserves_original_pngs(self) -> None:
        name = "子目录/红色%2f100% #1.png"
        red_root, blue_root = self.root / "red", self.root / "blue"
        red = self.png(red_root / name, "red")
        blue = self.png(blue_root / name, "blue")
        third = self.root / "third"
        self.png(third / "images" / name, "green")
        previous_cwd = Path.cwd()
        os.chdir(third)
        self.addCleanup(os.chdir, previous_cwd)

        first = ProjectAssets(red_root, bundled_dir=None, legacy_dir=None)
        second = ProjectAssets(blue_root, bundled_dir=None, legacy_dir=None)
        self.bridge.set_project_assets(first)
        self.assertEqual(self.fetch(first.url(name)), (200, "image/png", red))
        self.assertEqual(self.fetch(second.url(name))[0], 404)

        self.bridge.set_project_assets(second)
        self.assertEqual(self.fetch(first.url(name))[0], 404)
        self.assertEqual(self.fetch(second.url(name)), (200, "image/png", blue))
        (blue_root / name).unlink()
        self.assertEqual(self.fetch(second.url(name))[0], 404)
        reopened = ProjectAssets(red_root, bundled_dir=None, legacy_dir=None)
        self.bridge.set_project_assets(reopened)
        self.assertEqual(self.fetch(first.url(name))[0], 404)
        self.assertEqual(self.fetch(reopened.url(name)), (200, "image/png", red))

    def test_lookup_honors_allowlist_and_never_exposes_legacy_or_parent_files(self) -> None:
        project = self.root / "project"
        bundled = self.root / "bundled"
        legacy = self.root / "legacy"
        project_png = self.png(project / "shadow.png", "red")
        self.png(bundled / "shadow.png", "blue")
        self.png(bundled / "conflict.png", "blue")
        self.png(legacy / "conflict.png", "green")
        bundled_png = self.png(bundled / "allowed.png", "blue")
        self.png(bundled / "unlisted.png", "blue")
        self.png(legacy / "legacy.png", "green")
        self.png(self.root / "secret.png", "green")
        fonts = self.root / "font-cache"
        fonts.mkdir()
        font_bytes = b"separate font cache"
        (fonts / "cjk.bin").write_bytes(font_bytes)

        resources = ProjectAssets(project, bundled_dir=bundled, legacy_dir=legacy,
                                  builtin_names={"allowed.png", "shadow.png", "conflict.png"})
        self.bridge.set_project_assets(resources)
        self.bridge.set_preview_font_root(fonts)
        self.assertEqual(self.fetch(resources.url("shadow.png")), (200, "image/png", project_png))
        self.assertEqual(self.fetch(resources.url("allowed.png")), (200, "image/png", bundled_png))
        status, _, body = self.fetch("/assets/preview_fonts/cjk.bin")
        self.assertEqual((status, body), (200, font_bytes))
        prefix = f"/assets/project/{resources.token}/"
        for path in (
            "/assets/project/shadow.png",
            prefix + "unlisted.png",
            prefix + "legacy.png",
            prefix + "cjk.bin",
            prefix + "conflict.png",
            prefix + "%FF.png",
            prefix + "%2e%2e/secret.png",
            prefix + "%2e%2e%5csecret.png",
            "/assets/preview_fonts/%2e%2e/secret.png",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.fetch(path)[0], 404)

        self.bridge.set_project_assets(ProjectAssets(bundled_dir=None, legacy_dir=None))
        self.assertEqual(self.fetch(resources.url("shadow.png"))[0], 404)
        status, _, body = self.fetch("/assets/preview_fonts/cjk.bin")
        self.assertEqual((status, body), (200, font_bytes))

    def test_versioned_fonts_never_return_another_subset_with_the_same_name(self) -> None:
        path = "/assets/preview_fonts/cjk.bin"
        old_url = path + "?v=" + hashlib.sha256(b"old").hexdigest()
        for data in (b"old", b"new"):
            folder = self.root / data.decode()
            folder.mkdir()
            (folder / "cjk.bin").write_bytes(data)
            self.bridge.set_preview_font_root(folder)
        self.assertEqual(self.fetch(path)[2], b"new")
        self.assertEqual(self.fetch(old_url)[2], b"old")
        self.assertEqual(self.fetch(path + "?v=" + hashlib.sha256(b"new").hexdigest())[2], b"new")
        for suffix in ("?v=", "?v=wrong", "?v=" + "1" * 64, old_url[len(path):] + "&v=wrong"):
            self.assertEqual(self.fetch(path + suffix)[0], 404)
        (self.root / "old" / "cjk.bin").write_bytes(b"replaced")
        self.assertEqual(self.fetch(old_url)[0], 404)

    def test_context_can_switch_while_an_old_asset_is_resolving(self) -> None:
        resolving = Event()
        release = Event()

        class SlowAssets(ProjectAssets):
            def resolve(self, name: str) -> Path | None:
                resolving.set()
                if not release.wait(10):
                    raise TimeoutError("test did not release pending asset resolution")
                return super().resolve(name)

        name = "shared.png"
        old_root, new_root = self.root / "old", self.root / "new"
        self.png(old_root / name, "red")
        new_png = self.png(new_root / name, "blue")
        old = SlowAssets(old_root, bundled_dir=None, legacy_dir=None)
        new = ProjectAssets(new_root, bundled_dir=None, legacy_dir=None)
        self.bridge.set_project_assets(old)

        def switch_and_fetch() -> tuple[int, str, bytes]:
            self.bridge.set_project_assets(new)
            return self.fetch(new.url(name))

        with ThreadPoolExecutor(max_workers=2) as pool:
            in_flight = pool.submit(self.fetch, old.url(name))
            try:
                self.assertTrue(resolving.wait(5), "old asset request never reached the resolver")
                current = pool.submit(switch_and_fetch)
                self.assertEqual(current.result(timeout=5), (200, "image/png", new_png))
            finally:
                release.set()
            self.assertEqual(in_flight.result()[0], 404)


if __name__ == "__main__":
    unittest.main()
