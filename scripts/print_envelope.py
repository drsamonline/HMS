#!/usr/bin/env python3
"""Render a print envelope to PDF through print-kit, with a script that survives.

P2-01 print-kit adoption. ``backend/app/services/report_pdf.py`` draws every
string in Helvetica, which has no Devanagari glyphs, so a Hindi invoice comes
out as ``IIII III`` — silently. This is the path that prints it.

    python3 scripts/print_envelope.py --check
    python3 scripts/print_envelope.py envelope.json -o invoice.pdf
    python3 scripts/print_envelope.py envelope.json -o invoice.pdf --size a5 --header "HHMS"
    python3 scripts/print_envelope.py envelope.json --md          # the markdown only
    python3 scripts/print_envelope.py envelope.json --typ         # the .typ source

Needs print-kit (``PRINT_KIT=/path/to/print-kit.js``, or cloned beside this
repo) and a typst binary for it to find (``PRINT_KIT_TYPST``). Exit codes:
0 ok, 2 a usage or input error, 3 print-kit or typst missing.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.services.report_md import envelope_to_markdown  # noqa: E402


def find_kit() -> Path | None:
    env = os.environ.get("PRINT_KIT")
    candidates = [Path(env)] if env else []
    candidates.append(REPO_ROOT.parent / "Print-kit" / "print-kit.js")
    candidates.append(REPO_ROOT / "vendor" / "print-kit.js")
    for c in candidates:
        if c and c.is_file():
            return c
    return None


def run_kit(kit: Path, args: list[str], stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["node", str(kit), *args],
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="A print envelope as a PDF, through print-kit.")
    ap.add_argument("envelope", nargs="?", help="envelope JSON file, or - for stdin")
    ap.add_argument("-o", "--out", help="write the PDF here")
    ap.add_argument("--md", action="store_true", help="print the markdown instead of rendering")
    ap.add_argument("--typ", action="store_true", help="print the .typ source instead of rendering")
    ap.add_argument("--size", default="a4")
    ap.add_argument("--margin", default="20mm")
    ap.add_argument("--header", default="HHMS")
    ap.add_argument("--check", action="store_true", help="say whether print-kit and typst are present")
    args = ap.parse_args(argv)

    kit = find_kit()
    if args.check:
        if not kit:
            print("print-kit not found. Clone drsamonline/Print-kit beside this repo, or set PRINT_KIT.")
            return 3
        r = run_kit(kit, ["--check"])
        print(r.stdout.strip() or r.stderr.strip())
        return 0 if r.returncode == 0 else 3

    if not args.envelope:
        print("print_envelope: give an envelope JSON file (or --check)", file=sys.stderr)
        return 2
    try:
        if args.envelope == "-":
            envelope = json.load(sys.stdin)
        else:
            envelope = json.loads(Path(args.envelope).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"print_envelope: {exc}", file=sys.stderr)
        return 2

    try:
        md = envelope_to_markdown(envelope)
    except (TypeError, ValueError) as exc:
        print(f"print_envelope: {exc}", file=sys.stderr)
        return 2

    if args.md:
        sys.stdout.write(md)
        return 0

    if not kit:
        print(
            "print_envelope: print-kit not found. Clone drsamonline/Print-kit beside this "
            "repo, or set PRINT_KIT=/path/to/print-kit.js",
            file=sys.stderr,
        )
        return 3

    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "envelope.md"
        src.write_text(md, encoding="utf-8")
        extra = ["--typ"] if args.typ else ["-o", str(Path(args.out).resolve()) if args.out else ""]
        if not args.typ and not args.out:
            print("print_envelope: give -o file.pdf (or --typ)", file=sys.stderr)
            return 2
        r = run_kit(
            kit,
            [str(src), *extra, "--size", args.size, "--margin", args.margin, "--header", args.header],
        )
    if r.stdout:
        sys.stdout.write(r.stdout)
    if r.returncode != 0:
        msg = (r.stderr or r.stdout).strip()
        print(f"print_envelope: {msg}", file=sys.stderr)
        return 3 if "typst" in msg.lower() or "print-kit" in msg.lower() else 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
