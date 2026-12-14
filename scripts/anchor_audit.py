#!/usr/bin/env python3
"""Record, or check, the audit chain's head outside the database.

    python scripts/anchor_audit.py --record            # append the current head
    python scripts/anchor_audit.py --verify            # does the trail reach it?
    python scripts/anchor_audit.py --show              # the anchors, oldest first

Why this exists, in the words of the module it protects. ``audit_chain``'s own
docstring says it cannot detect "an attacker who recomputes every subsequent
hash … why the head hash is worth recording somewhere the attacker cannot
reach". ``head_hash()`` was written for exactly that and called from nowhere but
a test, so the one attack the module names was the one it did not defend
against. This is the caller.

**Run it after every backup, and copy `data/audit-anchor.log` somewhere else.**
An anchor on the same disk as the database is only half the control: whoever can
rewrite the trail can usually also append to the file. The guarantee becomes real
when the file leaves the machine — a network share, another PC, a printed page
taped into the register.

Exit codes: 0 intact (or recorded), 1 the trail does not reach the anchor, 2 could not run.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend"))


async def _run(args: argparse.Namespace) -> int:
    from app.db.session import get_session_factory
    from app.services.audit_anchor import (
        AnchorError,
        anchor_path,
        read_anchors,
        record_anchor,
        verify_anchor,
    )

    path = Path(args.file) if args.file else None

    if args.show:
        anchors = read_anchors(path)
        if not anchors:
            print(f"no anchors in {anchor_path(path)}")
            return 0
        for anchor in anchors:
            print(f"{anchor.get('recorded_at', '?')}  id={anchor.get('audit_id')}  "
                  f"{str(anchor.get('row_hash'))[:16]}…  {anchor.get('note', '')}".rstrip())
        print(f"\n{len(anchors)} anchor(s) in {anchor_path(path)}")
        return 0

    factory = get_session_factory()
    async with factory() as session:
        if args.record:
            try:
                anchor = await record_anchor(session, path, note=args.note)
            except AnchorError as exc:
                print(f"anchor_audit: {exc}", file=sys.stderr)
                return 2
            print(f"anchored id={anchor['audit_id']} {anchor['row_hash'][:16]}… "
                  f"to {anchor_path(path)}")
            return 0

        report = await verify_anchor(session, path)
        state = "intact" if report.intact else "BROKEN"
        print(f"trail {state}: {report.checked} row(s) checked")
        if report.anchored_id is None:
            print("  no anchor recorded — a full rewrite of the trail would pass every check")
        else:
            print(f"  anchored at id={report.anchored_id} {str(report.anchored_hash)[:16]}…")
        if report.reason:
            print(f"  {report.reason}")
        return 0 if report.intact else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Anchor the audit chain's head outside the database.")
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--record", action="store_true", help="append the current head")
    group.add_argument("--verify", action="store_true", help="check the trail against the last anchor")
    group.add_argument("--show", action="store_true", help="print the recorded anchors")
    ap.add_argument("--file", help="anchor file (default: <data>/audit-anchor.log)")
    ap.add_argument("--note", default="", help="why this anchor was taken")
    args = ap.parse_args(argv)
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
