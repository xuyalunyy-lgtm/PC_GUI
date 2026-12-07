import hashlib
import io
import tarfile
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import infrastructure.lvgl_simulator as simulator


def _sdl_archive(*, complete=True):
    output = io.BytesIO()
    fields = ("header", "import_lib", "dll") if complete else ("header",)
    with tarfile.open(fileobj=output, mode="w:gz") as bundle:
        for field in fields:
            data = f"fixture {field}".encode("ascii")
            member = tarfile.TarInfo("SDL-fixture/" + simulator.SDL2_RUNTIME[field])
            member.size = len(data)
            bundle.addfile(member, io.BytesIO(data))
    return output.getvalue()


class SdlRuntimeCacheTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.payload = _sdl_archive()
        self.digest_patch = patch.dict(simulator.SDL2_RUNTIME, sha256=hashlib.sha256(self.payload).hexdigest())
        self.digest_patch.start()
        self.addCleanup(self.digest_patch.stop)

    def download_fixture(self, _url, archive, **_kwargs):
        archive.write_bytes(self.payload)

    def test_locked_legacy_archive_is_untouched_and_complete_cache_reused(self):
        package_root = self.root / "sdl2"
        package_root.mkdir()
        legacy = package_root / f".{simulator.SDL2_RUNTIME['directory']}.tar.gz"
        # On Windows this open handle disallows deleting the legacy archive.
        with legacy.open("wb") as held_archive:
            held_archive.write(b"another worker owns this file")
            held_archive.flush()
            with patch.object(simulator, "_download_file", side_effect=self.download_fixture) as download:
                profile, _ = simulator.prepare_sdl2_runtime(self.root)
                download.assert_called_once()
                self.assertNotEqual(download.call_args.args[1], legacy)
                cached, status = simulator.prepare_sdl2_runtime(self.root)
                download.assert_called_once()
                self.assertEqual(cached, profile)
                self.assertIn("已有缓存", status[0])
        self.assertEqual(legacy.read_bytes(), b"another worker owns this file")
        self.assertEqual(profile, simulator.sdl2_paths_at(self.root))

    def test_parallel_workers_publish_one_complete_cache_without_shared_temporary_files(self):
        downloads = []
        download_barrier = threading.Barrier(2)
        publish_barrier = threading.Barrier(2)
        target = self.root / "sdl2" / simulator.SDL2_RUNTIME["directory"]
        original_rename = Path.rename

        def download(_url, archive, **_kwargs):
            downloads.append(archive)
            download_barrier.wait(timeout=10)
            archive.write_bytes(self.payload)

        def publish(path, destination):
            if destination == target:
                publish_barrier.wait(timeout=10)
            return original_rename(path, destination)

        with patch.object(simulator, "_download_file", side_effect=download), patch.object(Path, "rename", publish):
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(simulator.prepare_sdl2_runtime, self.root) for _ in range(2)]
                results = [future.result(timeout=15) for future in futures]
        self.assertEqual(len(set(downloads)), 2)
        self.assertEqual(results[0][0], results[1][0])
        self.assertEqual(results[0][0], simulator.sdl2_paths_at(self.root))
        self.assertEqual(list(target.parent.iterdir()), [target])
        self.assertEqual(sum("已有缓存" in result[1][0] for result in results), 1)

    def test_cancelled_worker_does_not_remove_another_workers_download(self):
        cancelled = threading.Event()
        download_barrier = threading.Barrier(2)

        def download(_url, archive, *, cancel_event=None, **_kwargs):
            archive.write_bytes(self.payload)
            download_barrier.wait(timeout=10)
            if cancel_event is cancelled:
                cancelled.set()

        with patch.object(simulator, "_download_file", side_effect=download):
            with ThreadPoolExecutor(max_workers=2) as pool:
                old_worker = pool.submit(simulator.prepare_sdl2_runtime, self.root, cancel_event=cancelled)
                new_worker = pool.submit(simulator.prepare_sdl2_runtime, self.root)
                with self.assertRaises(simulator.OperationCancelled):
                    old_worker.result(timeout=15)
                profile, _ = new_worker.result(timeout=15)
        self.assertEqual(profile, simulator.sdl2_paths_at(self.root))
        self.assertEqual(len(list((self.root / "sdl2").iterdir())), 1)

    def test_incomplete_archive_is_not_published_and_can_be_retried(self):
        incomplete = _sdl_archive(complete=False)
        with patch.dict(simulator.SDL2_RUNTIME, sha256=hashlib.sha256(incomplete).hexdigest()):
            with patch.object(simulator, "_download_file", side_effect=lambda _url, archive, **_kw: archive.write_bytes(incomplete)):
                with self.assertRaisesRegex(FileNotFoundError, "SDL2"):
                    simulator.prepare_sdl2_runtime(self.root)
        self.assertEqual(list((self.root / "sdl2").iterdir()), [])
        with patch.object(simulator, "_download_file", side_effect=self.download_fixture):
            profile, _ = simulator.prepare_sdl2_runtime(self.root)
        self.assertTrue(Path(profile["sdl_dll"]).is_file())

    def test_unknown_incomplete_directory_is_not_overwritten(self):
        target = self.root / "sdl2" / simulator.SDL2_RUNTIME["directory"]
        target.mkdir(parents=True)
        marker = target / "user-file.txt"
        marker.write_text("preserve", encoding="utf-8")
        with patch.object(simulator, "_download_file") as download:
            with self.assertRaises(FileExistsError):
                simulator.prepare_sdl2_runtime(self.root)
        download.assert_not_called()
        self.assertEqual(marker.read_text(encoding="utf-8"), "preserve")

    def test_bad_checksum_does_not_publish_or_leave_shared_archive(self):
        with patch.dict(simulator.SDL2_RUNTIME, sha256="wrong"):
            with patch.object(simulator, "_download_file", side_effect=self.download_fixture):
                with self.assertRaisesRegex(ValueError, "SDL2"):
                    simulator.prepare_sdl2_runtime(self.root)
        self.assertEqual(list((self.root / "sdl2").iterdir()), [])

    def test_download_cleanup_lock_does_not_mask_original_error(self):
        archive = self.root / "download.tar.gz"

        def failed_download(*_args, **_kwargs):
            archive.write_bytes(b"partial data")
            raise ValueError("original response error")

        with patch.object(simulator.urllib.request, "urlopen", side_effect=failed_download):
            with patch.object(Path, "unlink", side_effect=PermissionError("cleanup file lock")):
                with self.assertRaisesRegex(OSError, "original response error"):
                    simulator._download_file("https://invalid.example/archive", archive)

    def test_cache_published_between_discovery_and_directory_check_is_reused(self):
        original_discover = simulator.sdl2_paths_at
        for publish_at in (1, 2):
            with self.subTest(publish_at=publish_at):
                runtime = self.root / str(publish_at)
                calls = 0

                def discover(root):
                    nonlocal calls
                    if root == runtime:
                        calls += 1
                        if calls == publish_at:
                            package = runtime / "sdl2" / simulator.SDL2_RUNTIME["directory"]
                            for field in ("header", "import_lib", "dll"):
                                file = package / simulator.SDL2_RUNTIME[field]
                                file.parent.mkdir(parents=True, exist_ok=True)
                                file.write_bytes(b"concurrent cache")
                            return {}
                    return original_discover(root)

                with patch.object(simulator, "sdl2_paths_at", side_effect=discover):
                    with patch.object(simulator, "_download_file", side_effect=self.download_fixture) as download:
                        profile, status = simulator.prepare_sdl2_runtime(runtime)
                self.assertEqual(profile, original_discover(runtime))
                self.assertIn("已有缓存", status[0])
                self.assertEqual(download.call_count, publish_at - 1)


if __name__ == "__main__":
    unittest.main()
