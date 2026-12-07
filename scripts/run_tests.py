"""Discover all tests and run a dependency tier without maintaining a file allowlist."""
from __future__ import annotations

import argparse
import os
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SUITES = ("dist", "fast", "integration", "e2e")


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


def partition(tests) -> dict[str, list[unittest.TestCase]]:
    groups: dict[str, list[unittest.TestCase]] = {name: [] for name in SUITES}
    for test in tests:
        groups[suite_for(test)].append(test)
    return groups


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=(*SUITES, "all"), default="fast")
    parser.add_argument("--list", action="store_true", help="List tests without running them")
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
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(selected))
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
