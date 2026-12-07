import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from infrastructure.lvgl_simulator import SimulatorProject, configure_and_build, find_executable, runtime_profile_at

TEST_SUITE = "integration"
SIMULATOR = "infrastructure.lvgl_simulator"


class NativeCMakeCacheTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        build = root / "build"
        build.mkdir()
        self.project = SimulatorProject(root, root / "generated", build)
        self.cache = build / "CMakeCache.txt"
        self.graph = build / "build.ninja"
        self.cmake_files = build / "CMakeFiles"
        self.timestamp = time.time() - 30
        self.profile = {}
        for tool in ("cmake", "ninja", "compiler"):
            path = root / f"{tool}.exe"
            path.touch()
            self.profile[tool] = str(path)
        self.starting_entries = {
            "CMAKE_COMMAND:INTERNAL": Path(self.profile["cmake"]).as_posix(),
            "CMAKE_C_COMPILER:STRING": Path(self.profile["compiler"]).as_posix(),
            "CMAKE_MAKE_PROGRAM:UNINITIALIZED": self.profile["ninja"],
            "CMAKE_GENERATOR:INTERNAL": "Ninja",
            "CMAKE_HOME_DIRECTORY:INTERNAL": root.as_posix(),
            "CMAKE_CACHEFILE_DIR:INTERNAL": build.as_posix(),
        }
        cleanup = patch(f"{SIMULATOR}._stop_stale_build_processes")
        cleanup.start()
        self.addCleanup(cleanup.stop)

    def write_metadata(self, entries):
        self.cmake_files.mkdir(exist_ok=True)
        self.cache.write_text("".join(f"{key}={value}\n" for key, value in entries.items()), encoding="utf-8")
        self.graph.write_text("# CMake generated\n", encoding="utf-8")
        for path in (self.cache, self.graph):
            os.utime(path, (self.timestamp, self.timestamp))

    def test_toolchain_and_directory_drift_make_cmake_start_clean(self):
        alternate = self.project.root / "old-tool.exe"
        alternate.touch()  # The old portable copy may still be installed.
        keep = self.project.build_dir / "SDL2.dll"
        keep.touch()
        cases = (
            ("old compiler", {"CMAKE_C_COMPILER:STRING": alternate.as_posix()}),
            ("old CMake", {"CMAKE_COMMAND:INTERNAL": alternate.as_posix()}),
            ("wrong generator", {"CMAKE_GENERATOR:INTERNAL": "MinGW Makefiles"}),
            ("old Ninja", {"CMAKE_MAKE_PROGRAM:UNINITIALIZED": alternate.as_posix()}),
            ("unset Ninja", {"CMAKE_MAKE_PROGRAM:UNINITIALIZED": "CMAKE_MAKE_PROGRAM-NOTFOUND"}),
            ("missing Ninja", {"CMAKE_MAKE_PROGRAM:UNINITIALIZED": None}),
            ("old source", {"CMAKE_HOME_DIRECTORY:INTERNAL": self.project.root.parent.as_posix()}),
            ("old build", {"CMAKE_CACHEFILE_DIR:INTERNAL": self.project.root.as_posix()}),
            ("old Ninja graph", {}),
        )
        for label, changes in cases:
            with self.subTest(label=label):
                entries = {
                    key: value for key, value in (self.starting_entries | changes).items()
                    if value is not None
                }
                self.write_metadata(entries)
                if label == "old Ninja graph":
                    os.utime(self.graph, (self.timestamp - 10, self.timestamp - 10))

                def run(command, **kwargs):
                    if command[1] == "-S":
                        self.assertFalse(self.cache.exists())
                        self.assertFalse(self.graph.exists())
                        self.assertFalse(self.cmake_files.exists())
                        self.assertTrue(keep.is_file())
                        self.assertIn(f"-DCMAKE_MAKE_PROGRAM={self.profile['ninja']}", command)
                        self.assertIn(f"-DCMAKE_C_COMPILER={self.profile['compiler']}", command)
                    return CompletedProcess(command, 0, "", "")

                with patch(f"{SIMULATOR}._run_cancellable", side_effect=run) as invoke:
                    self.assertEqual(configure_and_build(self.project, self.profile)[0], 0)
                self.assertEqual([call.args[0][1] for call in invoke.call_args_list], ["-S", "--build"])

    def test_valid_cache_reconfigures_only_for_cmake_inputs_or_missing_graph(self):
        cmake_lists = self.project.root / "CMakeLists.txt"
        conf = self.project.root / "lv_conf.h"
        main = self.project.root / "simulator_main.c"
        for path in (cmake_lists, conf, main):
            path.touch()
            os.utime(path, (self.timestamp - 10, self.timestamp - 10))
        passed = CompletedProcess([], 0, "", "")
        with patch(f"{SIMULATOR}._run_cancellable", return_value=passed) as invoke:
            for path, configure in ((None, False), (main, False), (cmake_lists, True), (conf, True), (self.graph, True)):
                with self.subTest(path=path):
                    self.write_metadata(self.starting_entries)
                    if path == self.graph:
                        path.unlink()
                    elif path is not None:
                        os.utime(path, (self.timestamp + 10, self.timestamp + 10))
                    invoke.reset_mock()
                    self.assertEqual(configure_and_build(self.project, self.profile)[0], 0)
                    commands = [call.args[0][1] for call in invoke.call_args_list]
                    self.assertEqual(commands, ["-S", "--build"] if configure else ["--build"])
                    if path is not None and path != self.graph:
                        os.utime(path, (self.timestamp - 10, self.timestamp - 10))

    def test_configure_failure_keeps_a_valid_looking_graph_ineligible(self):
        self.write_metadata(self.starting_entries)
        conf = self.project.root / "lv_conf.h"
        conf.touch()  # Force the first configure of the otherwise valid pair.
        failed = CompletedProcess([], 1, "", "configuration failed")
        passed = CompletedProcess([], 0, "", "")
        with patch(f"{SIMULATOR}._run_cancellable", return_value=failed) as invoke:
            self.assertEqual(configure_and_build(self.project, self.profile), (1, "configuration failed"))
            self.assertEqual([call.args[0][1] for call in invoke.call_args_list], ["-S"])
        self.assertTrue(self.graph.is_file())
        os.utime(conf, (self.timestamp - 10, self.timestamp - 10))

        def recovered(command, **kwargs):
            if command[1] == "-S":
                self.assertFalse(self.cache.exists())
                self.write_metadata(self.starting_entries)
            return passed

        with patch(f"{SIMULATOR}._run_cancellable", side_effect=recovered) as invoke:
            self.assertEqual(configure_and_build(self.project, self.profile)[0], 0)
            self.assertEqual([call.args[0][1] for call in invoke.call_args_list], ["-S", "--build"])
            invoke.reset_mock()
            code, output = configure_and_build(self.project, self.profile)
            self.assertEqual(code, 0)
            self.assertIn("skip cmake configure", output)
            self.assertEqual([call.args[0][1] for call in invoke.call_args_list], ["--build"])


class PackagedNativeCMakeCacheTests(unittest.TestCase):
    TEST_SUITE = "e2e"

    def test_build_recovers_from_portable_cache_migration(self):
        runtime = os.environ.get("LVGL_TEST_CMAKE_RUNTIME")
        if not runtime:
            self.skipTest("set LVGL_TEST_CMAKE_RUNTIME to the packaged runtime directory")
        profile = runtime_profile_at(Path(runtime))
        self.assertTrue(profile, f"incomplete packaged runtime: {runtime}")
        with tempfile.TemporaryDirectory(prefix="lvgl-cmake-cache-") as temp, \
             patch(f"{SIMULATOR}._stop_stale_build_processes"):
            root = Path(temp).resolve()
            project = SimulatorProject(root, root / "generated", root / "build")
            (root / "CMakeLists.txt").write_text(
                "cmake_minimum_required(VERSION 3.20)\nproject(cache_recovery C)\n"
                "add_executable(ui_lvgl_simulator main.c)\n",
                encoding="utf-8",
            )
            (root / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
            cache = project.build_dir / "CMakeCache.txt"
            graph = project.build_dir / "build.ninja"
            mutations = {
                "old compiler": (r"^CMAKE_C_COMPILER:[^\n]+", "CMAKE_C_COMPILER:FILEPATH=old-package/bin/clang.exe"),
                "missing Ninja": (r"^CMAKE_MAKE_PROGRAM:[^\n]+\n", ""),
                "failed configure with old graph": None,
            }
            code, output = configure_and_build(project, profile)
            self.assertEqual(code, 0, output)
            for label, mutation in mutations.items():
                with self.subTest(label=label):
                    original_mtime = cache.stat().st_mtime
                    if mutation is None:
                        os.utime(graph, (original_mtime - 60, original_mtime - 60))
                    else:
                        pattern, replacement = mutation
                        text, count = re.subn(pattern, replacement, cache.read_text(encoding="utf-8"), flags=re.MULTILINE)
                        self.assertEqual(count, 1)
                        cache.write_text(text, encoding="utf-8")
                        os.utime(cache, (original_mtime, original_mtime))
                    exe = find_executable(project)
                    self.assertIsNotNone(exe)
                    exe.unlink()
                    messages = []
                    code, output = configure_and_build(project, profile, progress_callback=messages.append)
                    self.assertEqual(code, 0, output)
                    self.assertIn("配置 CMake 工程", messages)
                    self.assertIsNotNone(find_executable(project))
                    code, output = configure_and_build(project, profile)
                    self.assertEqual(code, 0, output)
                    self.assertIn("skip cmake configure", output)
            # An old package may already have overwritten CMakeCache with the
            # new path while project() still reads the old compiler metadata.
            record, = (project.build_dir / "CMakeFiles").glob("*/CMakeCCompiler.cmake")
            text, count = re.subn(r'^set\(CMAKE_C_COMPILER "[^"]+"\)', 'set(CMAKE_C_COMPILER "old-package/bin/clang.exe")',
                                  record.read_text(encoding="utf-8"), flags=re.MULTILINE)
            self.assertEqual(count, 1)
            record.write_text(text, encoding="utf-8")
            code, output = configure_and_build(project, profile)
            self.assertEqual(code, 0, output)
            self.assertNotIn("old-package/bin/clang.exe", record.read_text(encoding="utf-8"))
