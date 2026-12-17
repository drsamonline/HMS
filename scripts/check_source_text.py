#!/usr/bin/env python3
"""Refuse to ship a source file that carries a control character.

    python scripts/check_source_text.py
    python scripts/check_source_text.py --root /tmp/some/tree

Why this exists: `frontend/js/mrd.js` shipped with two literal C0 bytes - 0x01 and
0x02 - where an empty-state class and its words should have been, so a clerk opening
a patient with no documents read a `<div class="\\x01">\\x02</div>`: no style, no
sentence, nothing. It survived review because a control byte is invisible in every
editor and in every diff, and because nothing in the build looked at the bytes.

Tab, newline and carriage return are text. Everything else below 0x20 is not, and a
shipped file that carries one is either a corrupt edit or a smuggled instruction -
neither belongs in a build.

Exit codes: 0 clean, 1 a control character was found, 2 could not run.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# The surfaces that ship. Tests and fixtures are read by pytest, not by a hospital,
# but they are scanned too: a control byte in a fixture is the same corrupt edit.
SCANNED = ("frontend", "backend", "scripts", "tools", "docs")

TEXT_SUFFIXES = {
    ".js", ".mjs", ".cjs", ".css", ".html", ".py", ".md", ".json", ".yml", ".yaml",
    ".toml", ".ini", ".txt", ".sql", ".sh", ".ps1", ".cfg", ".env", ".tsv", ".csv",
}

ALLOWED = {0x09, 0x0A, 0x0D}  # tab, newline, carriage return


def _describe(byte: int) -> str:
    return f"0x{byte:02x}"


def scan(root: Path) -> list[tuple[Path, int, int, int]]:
    """Every (path, line, column, byte) that carries a C0 control character."""
    findings: list[tuple[Path, int, int, int]] = []
    for name in SCANNED:
        base = root / name
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES:
                continue
            if ".git" in path.parts or "__pycache__" in path.parts:
                continue
            try:
                data = path.read_bytes()
            except OSError:
                continue
            line = 1
            column = 0
            for byte in data:
                if byte == 0x0A:
                    line += 1
                    column = 0
                    continue
                column += 1
                if byte < 0x20 and byte not in ALLOWED:
                    findings.append((path, line, column, byte))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        default=str(ROOT),
        help="tree to scan (default: the repository this script lives in)",
    )
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"cannot scan {root}: not a directory", file=sys.stderr)
        return 2

    findings = scan(root)
    if not findings:
        print(f"clean: no control characters in {len(SCANNED)} shipped surfaces under {root}")
        return 0

    print(f"{len(findings)} control character(s) in shipped source:")
    for path, line, column, byte in findings:
        try:
            shown = path.relative_to(root)
        except ValueError:
            shown = path
        print(f"  {shown}:{line}:{column}: {_describe(byte)}")
    print()
    print("A control character is invisible in an editor and in a diff. Replace it with the")
    print("text it was standing in for - an empty state that says nothing is still a bug.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
