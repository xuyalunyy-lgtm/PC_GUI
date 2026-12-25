"""Windowed release entry point, including CLI subcommands and package self-test."""
from __future__ import annotations

import argparse
import ctypes
import multiprocessing
from pathlib import Path
import sys
import traceback


CLI_SUBCOMMANDS = frozenset({"generate", "pack", "unpack", "install-sdk", "sdk-status", "doctor", "resource-report"})

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> int:
    from infrastructure.paths import DATA_ROOT, ensure_user_data

    ensure_user_data()
    # PyInstaller's windowed bootloader has no stdout/stderr. Keep startup and
    # subprocess diagnostics available instead of failing on a missing stream.
    if sys.stdout is None:
        sys.stdout = (DATA_ROOT / "launcher.log").open("a", encoding="utf-8", buffering=1)
    if sys.stderr is None:
        sys.stderr = sys.stdout
    if len(sys.argv) > 1 and sys.argv[1] in CLI_SUBCOMMANDS:
        from ui_productivity import main as cli_main
        return cli_main()
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--self-test-json", type=Path)
    parser.add_argument("--require-native-sdk", action="store_true")
    parser.add_argument("--verify-native-compile", action="store_true")
    args, remaining = parser.parse_known_args()
    if args.self_test_json is not None:
        from desktop.package_diagnostics import run_self_test
        return run_self_test(
            args.self_test_json,
            require_native_sdk=bool(args.require_native_sdk),
            verify_native_compile=bool(args.verify_native_compile),
        )
    from ui_editor import main as editor_main
    result = editor_main(remaining)
    if result and "--automation-result" not in remaining:
        ctypes.windll.user32.MessageBoxW(
            None,
            "应用启动失败。请确认完整解压应用目录且系统已安装 Microsoft Edge WebView2 Runtime。\n"
            f"详细日志：{DATA_ROOT / 'ui_productivity_gui.log'}",
            "LVGL GUI", 0x10,
        )
    return result


if __name__ == "__main__":
    multiprocessing.freeze_support()
    try:
        raise SystemExit(main())
    except Exception:
        detail = traceback.format_exc()
        try:
            from infrastructure.paths import DATA_ROOT
            DATA_ROOT.mkdir(parents=True, exist_ok=True)
            (DATA_ROOT / "startup-error.log").write_text(detail, encoding="utf-8")
        except Exception:
            pass
        if (len(sys.argv) <= 1 or sys.argv[1] not in CLI_SUBCOMMANDS) and "--self-test-json" not in sys.argv and "--automation-result" not in sys.argv:
            ctypes.windll.user32.MessageBoxW(None, detail, "LVGL GUI 启动错误", 0x10)
        raise SystemExit(1)
