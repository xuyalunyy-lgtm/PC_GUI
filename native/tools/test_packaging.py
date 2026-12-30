"""Run the real Windows release script on tiny, isolated fixture packages."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import zipfile


@unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Requires Windows PowerShell 7")
class ReleaseLayoutTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "发布 验证"
        self.build = self.root / "build"
        self.output = self.root / "release"
        self.app = self.output / "LVGLStudio"
        self.archive = self.output / "LVGLStudio-windows-x64.zip"
        self.album = self.app / "examples/album.lvgs"
        self.put("runtime/native-deps/sbom/qtbase-6.8.3.spdx", "sbom")
        self.put("LICENSE", "license")
        self.put("native/tools/portable-readme.txt", "readme")
        shutil.copyfile(Path(__file__).resolve().parent / "package-windows.ps1",
                        self.root / "native/tools/package-windows.ps1")
        self.put("native/tools/build.ps1", """
            param($Jobs, $PortableOutput)
            New-Item -Path $PortableOutput -ItemType Directory -Force | Out-Null
            Set-Content -LiteralPath "$PortableOutput/LVGLStudio.exe" -Value $env:REVISION -NoNewline
            New-Item -Path "$PSScriptRoot/../../build/native-studio/evidence" -ItemType Directory -Force | Out-Null
            Set-Content -LiteralPath "$PSScriptRoot/../../build/native-studio/evidence/generated.txt" -Value "test"
        """)
        self.put("native/tools/stage-sdk.ps1", """
            param($Destination)
            New-Item -Path $Destination -ItemType Directory | Out-Null
            Set-Content -LiteralPath "$Destination/compiler.txt" -Value 'test'
        """)
        self.put("native/tools/test-portable.ps1", """
            param($Directory)
            if (!(Test-Path -LiteralPath "$Directory/sdk/compiler.txt")) { throw "Missing SDK" }
            if ($env:REVISION -eq 'bad') { throw "Portable fixture failed" }
        """)

    def put(self, relative, text):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf8")
        return path

    def package(self, revision, *, check=False, failure=None):
        # Simulate a clean checkout without touching the actual Git repository.
        command = """
            function git {
                $global:LASTEXITCODE = 0
                if ($args -contains 'rev-parse') { $env:REVISION }
            }
            & ./native/tools/package-windows.ps1
        """.strip()
        result = subprocess.run(["pwsh", "-NoProfile", "-Command", command + (" -CheckOnly" if check else "")],
                                cwd=self.root, env=dict(os.environ, REVISION=revision), timeout=60,
                                capture_output=True, text=True, encoding="utf8", errors="replace")
        if failure:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn(failure, result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_replace_only_after_validation_and_keep_local_album(self):
        self.package("first")
        self.assertFalse((self.build / "native-studio/evidence").exists())
        self.put("release/LVGLStudio/examples/album.lvgs", "private")
        original = self.archive.read_bytes()
        self.package("bad", failure="Portable fixture failed")
        self.assertFalse((self.build / "native-studio/evidence").exists())
        self.package("check", check=True)
        self.assertEqual(self.archive.read_bytes(), original)
        self.assertEqual((self.app / "LVGLStudio.exe").read_text(), "first")
        self.package("second")
        self.assertEqual({p.name for p in self.output.iterdir()},
                         {"LVGLStudio", self.archive.name, self.archive.name + ".sha256"})
        self.assertEqual(self.album.read_text(), "private")
        self.assertEqual((self.app / "LVGLStudio.exe").read_text(), "second")
        with zipfile.ZipFile(self.archive) as archive:
            self.assertFalse(any("examples/" in p for p in archive.namelist()))
            manifest = json.loads(archive.read("LVGLStudio/package-manifest.json"))
            self.assertEqual(manifest["source_commit"], "second")
            self.assertFalse(manifest["source_dirty"])
        self.assertEqual(list(self.build.iterdir()), [self.build / "native-studio"])

    def test_upgrade_recognizes_only_the_complete_legacy_release(self):
        self.package("old")
        self.put("release/LVGLStudio/examples/album.lvgs", "personal")
        legacy = self.build / "windows"
        self.output.rename(legacy)
        (legacy / "dist").mkdir()
        (legacy / "LVGLStudio").rename(legacy / "dist/LVGLStudio")
        extra = self.put("build/windows/dist/other.txt", "user")
        self.package("new", failure="Other files in")
        self.assertEqual(extra.read_text(), "user")
        extra.unlink()
        self.package("new")
        self.assertFalse(legacy.exists())
        self.assertEqual(self.album.read_text(), "personal")
        with zipfile.ZipFile(self.archive) as archive:
            self.assertFalse(any("examples/" in p for p in archive.namelist()))

    def test_cleanup_requires_ownership_and_preserves_extra_files(self):
        abandoned = ".qt-123456789abc"
        self.put(f"build/{abandoned}/.lvglstudio-package", abandoned)
        self.put(f"build/{abandoned}/解压 验证/old.txt", "old")
        personal = self.put("build/.qt-aaaaaaaaaaaa/project.lvgs", "unrelated")
        capture = self.put("build/native-studio/evidence/developer.png", "saved")
        self.package("first")
        self.assertFalse((self.build / abandoned).exists())
        self.assertEqual(personal.read_text(), "unrelated")
        user_file = self.put("release/LVGLStudio/project.lvgs", "personal")
        self.package("second", failure="Extra or modified file")
        self.assertEqual(user_file.read_text(), "personal")
        self.assertEqual((self.app / "LVGLStudio.exe").read_text(), "first")
        self.assertEqual(capture.read_text(), "saved")
        self.assertEqual(set(self.build.iterdir()), {personal.parent, self.build / "native-studio"})
