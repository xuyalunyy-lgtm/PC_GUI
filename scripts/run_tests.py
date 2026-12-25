"""Discover all tests and run a dependency tier without maintaining a file allowlist."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SUITES = ("dist", "fast", "integration", "e2e")
# Python sources checked for names that only fail (NameError) when the line runs.
LINT_ROOTS = ("application", "codegen", "desktop", "domain", "infrastructure", "preview_wasm", "scripts", "tests",
              "ui_editor.py", "ui_productivity.py", "ui_productivity_gui.py")
_LINT_SKIP_DIRS = {"__pycache__", "node_modules", "dist", "out", "build-emscripten", "native-build", "native-build-fixtures"}


def flatten(suite: unittest.TestSuite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flatten(item)
        else:
            yield item


def suite_for(test: unittest.TestCase) -> str:
    """Method overrides class, then module; new unmarked tests default to fast."""
    cls = type(test)
    module = sys.modules[cls.__module__]
    default = getattr(cls, "TEST_SUITE", getattr(module, "TEST_SUITE", "fast"))
    suite = getattr(cls, "TEST_SUITES", {}).get(test._testMethodName, default)
    if suite not in SUITES:
        raise ValueError(f"Unknown TEST_SUITE {suite!r}: {test.id()}")
    return suite


class TimedResult(unittest.TextTestResult):
    """Text result that also records how long every test took."""

    def __init__(self, *args, **kwargs) -> None:  # noqa: ANN002, ANN003
        super().__init__(*args, **kwargs)
        self.durations: dict[str, float] = {}
        self._started: dict[str, float] = {}

    def startTest(self, test: unittest.TestCase) -> None:  # noqa: N802
        self._started[test.id()] = time.perf_counter()
        super().startTest(test)

    def stopTest(self, test: unittest.TestCase) -> None:  # noqa: N802
        super().stopTest(test)
        started = self._started.pop(test.id(), None)
        if started is not None:
            self.durations[test.id()] = time.perf_counter() - started


def report_durations(durations: dict[str, float], count: int, *, stream=sys.stderr) -> None:  # noqa: ANN001
    """Print the slowest tests and test modules."""
    if count <= 0 or not durations:
        return
    modules: dict[str, float] = {}
    for test_id, seconds in durations.items():
        module = test_id.rsplit(".", 2)[0]
        modules[module] = modules.get(module, 0.0) + seconds
    total = sum(durations.values())
    print(f"\nSlowest {min(count, len(durations))} of {len(durations)} tests ({total:.1f}s in tests):", file=stream)
    for test_id, seconds in sorted(durations.items(), key=lambda item: -item[1])[:count]:
        print(f"  {seconds:7.2f}s  {test_id}", file=stream)
    print(f"Slowest {min(count, len(modules))} modules:", file=stream)
    for module, seconds in sorted(modules.items(), key=lambda item: -item[1])[:count]:
        print(f"  {seconds:7.2f}s  {module}  ({100 * seconds / total:.0f}%)", file=stream)


def _lint_files(roots) -> list[Path]:  # noqa: ANN001
    files: list[Path] = []
    for name in roots:
        root = ROOT / name
        if root.is_file():
            files.append(root)
            continue
        for folder, dirs, names in os.walk(root):
            dirs[:] = sorted(d for d in dirs if d not in _LINT_SKIP_DIRS and not d.startswith("."))
            files.extend(Path(folder) / file for file in sorted(names) if file.endswith(".py"))
    return files


def undefined_names(roots=LINT_ROOTS) -> list[str]:  # noqa: ANN001
    """Return pyflakes' undefined-name (and syntax) errors; requires the pinned pyflakes."""
    from pyflakes import api, messages

    undefined = (messages.UndefinedName, messages.UndefinedExport, messages.UndefinedLocal)
    found: list[str] = []

    class Collect:
        def unexpectedError(self, filename, message) -> None:  # noqa: ANN001, N802
            found.append(f"{filename}: {message}")

        def syntaxError(self, filename, message, lineno, offset, text) -> None:  # noqa: ANN001, N802
            found.append(f"{filename}:{lineno}: {message}")

        def flake(self, message) -> None:  # noqa: ANN001
            if isinstance(message, undefined):
                found.append(str(message))

    reporter = Collect()
    for path in _lint_files(roots):
        api.checkPath(str(path), reporter)
    return found


def partition(tests) -> dict[str, list[unittest.TestCase]]:
    groups: dict[str, list[unittest.TestCase]] = {name: [] for name in SUITES}
    for test in tests:
        groups[suite_for(test)].append(test)
    return groups


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=(*SUITES, "all"), default="fast")
    parser.add_argument("--list", action="store_true", help="List tests without running them")
    parser.add_argument("--durations", type=int, default=10, metavar="N",
                        help="Show the N slowest tests and modules (0 to hide)")
    parser.add_argument("--durations-json", type=Path, metavar="PATH",
                        help="Also write every test's duration in seconds to PATH")
    args = parser.parse_args(argv)
    # Some existing tests resolve fixtures relative to the checkout.
    os.chdir(ROOT)
    # Keep Chinese CLI output deterministic for child Python processes on Windows.
    os.environ["PYTHONUTF8"] = "1"
    loader = unittest.TestLoader()
    groups = partition(flatten(loader.discover(str(ROOT / "tests" / "python"), pattern="test_*.py", top_level_dir=str(ROOT))))
    if loader.errors:
        for error in loader.errors:
            print(error, file=sys.stderr)
        return 1
    selected = [test for name in SUITES if args.suite in (name, "all") for test in groups[name]]
    print("Discovered: " + ", ".join(f"{name}={len(groups[name])}" for name in SUITES), flush=True)
    if args.list:
        for test in selected:
            print(f"{suite_for(test)} {test.id()}")
        return 0
    if not selected:
        parser.error(f"No tests discovered for suite {args.suite}")
    # The dedicated e2e tier owns the optional full fixture run.
    os.environ["RUN_SSIM_FIXTURES"] = "1" if args.suite in ("e2e", "all") else "0"
    os.environ["SSIM_WASM_ONLY"] = "0"
    result = unittest.TextTestRunner(verbosity=2, resultclass=TimedResult).run(unittest.TestSuite(selected))
    report_durations(result.durations, args.durations)
    if args.durations_json:
        args.durations_json.parent.mkdir(parents=True, exist_ok=True)
        args.durations_json.write_text(json.dumps(dict(sorted(result.durations.items())), indent=1) + "\n", encoding="utf-8")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
