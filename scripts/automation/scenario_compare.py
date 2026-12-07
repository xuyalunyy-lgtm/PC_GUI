#!/usr/bin/env python3
"""Compare two Agent GUI three-end scenario result JSON files."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from application.debug_scenario import compare_results


def main() -> int:
    parser = argparse.ArgumentParser(description="定位两个场景结果的首个状态差异")
    parser.add_argument("expected", type=Path)
    parser.add_argument("actual", type=Path)
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = parser.parse_args()
    expected = json.loads(args.expected.read_text(encoding="utf-8-sig"))
    actual = json.loads(args.actual.read_text(encoding="utf-8-sig"))
    result = compare_results(expected, actual)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif result.get("ok"):
        print("PASS：所有动作检查点一致")
    else:
        print(
            f"FAIL：动作 {int(result.get('index', 0)) + 1}，字段 {result.get('field')}；"
            f"预期 {result.get('expected')!r}，实际 {result.get('actual')!r}"
        )
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
