"""Rewrite tracked text files in the working tree to the line endings .gitattributes asks for.

Git converts line endings only when it writes a file, so a checkout made with
core.autocrlf=true (or edited by tools that write CRLF) keeps its old endings
until each file happens to be checked out again. This fixes them in place,
touching nothing but line endings, so it is safe with uncommitted edits.

    python scripts/normalize_eol.py          # rewrite files, list what changed
    python scripts/normalize_eol.py --check  # only report; exit 1 if any differ
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _git(*args: str, stdin: bytes | None = None) -> bytes:
    return subprocess.run(["git", *args], cwd=ROOT, input=stdin, capture_output=True, check=True).stdout


def wanted_endings() -> dict[str, bytes]:
    """Tracked text file -> the line ending its working-tree copy should use."""
    eol_info = _git("ls-files", "--eol", "-z").split(b"\0")
    text_files = []
    for entry in eol_info:
        if not entry:
            continue
        info, _, path = entry.partition(b"\t")
        if info.split()[0] in (b"i/lf", b"i/crlf", b"i/mixed", b"i/none"):  # not binary in the index
            text_files.append(path)
    if not text_files:
        return {}
    raw = _git("check-attr", "-z", "text", "eol", "--stdin", stdin=b"\0".join(text_files) + b"\0").split(b"\0")
    attrs: dict[bytes, dict[bytes, bytes]] = {}
    for path, name, value in zip(raw[0::3], raw[1::3], raw[2::3]):
        attrs.setdefault(path, {})[name] = value
    result: dict[str, bytes] = {}
    for path, values in attrs.items():
        if values.get(b"text") not in (b"set", b"auto"):
            continue  # -text / unset: byte-exact files are left alone
        result[path.decode("utf-8")] = b"\r\n" if values.get(b"eol") == b"crlf" else b"\n"
    return result


def normalize(data: bytes, newline: bytes) -> bytes:
    lf = data.replace(b"\r\n", b"\n")
    return lf if newline == b"\n" else lf.replace(b"\n", b"\r\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="Report files with other line endings; change nothing")
    args = parser.parse_args(argv)
    changed: list[str] = []
    for rel, newline in sorted(wanted_endings().items()):
        path = ROOT / rel
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            continue  # deleted in the working tree
        fixed = normalize(data, newline)
        if fixed != data:
            changed.append(rel)
            if not args.check:
                path.write_bytes(fixed)
    verb = "need" if args.check else "rewrote"
    print(f"{verb} line endings in {len(changed)} file(s)")
    for rel in changed:
        print("  " + rel)
    return 1 if args.check and changed else 0


if __name__ == "__main__":
    raise SystemExit(main())
