"""Anchoring the audit chain's head outside the database.

`services.audit_chain` already says, in its own docstring, what it cannot do:

    "An attacker who recomputes every subsequent hash … That is why the chain is
    described as tamper-evident rather than tamper-proof, and why the head hash is
    worth recording somewhere the attacker cannot reach."

`head_hash()` exists for exactly that, and until 2026-12-13 **nothing called it
outside a test**. So the trail could be rewritten from row one, hashes
recomputed, and every check would pass — the one attack the module names was the
one it did not defend against.

P1-07 asked for a "flowgger audit sink". flowgger is a Rust log collector that
ships syslog/Kafka/GELF to a collector; a LAN clinic running this server has no
collector and nothing to ship to, so the tool is the wrong shape for the
requirement. The requirement is real, though, and this is the smallest thing
that meets it: append the head of the chain to a file the database cannot
rewrite, and compare against it later.

What this gives you
-------------------
* **An edit anywhere in the trail is detectable**, because the last recorded
  anchor names a hash the attacker must reproduce without having the file.
* **A truncated trail is detectable**, because the anchor names an id the trail
  must still contain.
* It is append-only by construction: nothing here ever rewrites a line.

What it does not give you
-------------------------
The file lives on the same disk. An attacker who can write both the database and
this file can still rewrite history. Copy the anchor file somewhere else —
another machine, a network share, a printed page — and the guarantee becomes
real. That is a deployment decision, not a code one, and it is stated in the
server's README rather than implied.

Project : Hospital Homoeopathic Management System (HHMS)
Author  : Dr. Sohil Momin
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.runtime_paths import data_directory
from app.models.audit_log import AuditLog
from app.services.audit_chain import verify

__all__ = [
    "AnchorError",
    "AnchorReport",
    "anchor_path",
    "read_anchors",
    "record_anchor",
    "verify_anchor",
]


class AnchorError(RuntimeError):
    """The anchor file is unreadable or does not agree with the trail."""


def anchor_path(path: Path | None = None) -> Path:
    """Where anchors are appended. One JSON object per line, newest last."""
    return Path(path) if path is not None else data_directory() / "audit-anchor.log"


@dataclass(frozen=True)
class AnchorReport:
    """The result of comparing the trail against the last recorded anchor."""

    anchored_id: int | None
    anchored_hash: str | None
    checked: int
    intact: bool
    reason: str = ""


def read_anchors(path: Path | None = None) -> list[dict]:
    """Every anchor, oldest first. A malformed line is reported, not skipped."""
    file = anchor_path(path)
    if not file.exists():
        return []
    out: list[dict] = []
    for number, line in enumerate(file.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise AnchorError(f"anchor file line {number} is not JSON: {exc}") from exc
    return out


async def record_anchor(db: AsyncSession, path: Path | None = None, note: str = "") -> dict:
    """Append the current head of the chain. Never rewrites, never deduplicates.

    A second anchor for the same head is harmless and is recorded: the file is
    evidence of when the head was what it was, and "twice" is information.
    """
    result = await db.execute(select(AuditLog.id, AuditLog.row_hash).order_by(AuditLog.id.desc()).limit(1))
    row = result.first()
    if row is None:
        raise AnchorError("the audit trail is empty — there is no head to anchor")
    anchor = {
        "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "audit_id": int(row[0]),
        "row_hash": str(row[1]),
        "note": note,
    }
    file = anchor_path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(anchor, sort_keys=True) + "\n")
    return anchor


async def verify_anchor(db: AsyncSession, path: Path | None = None) -> AnchorReport:
    """Does the trail still reach the last anchor, and is the chain intact?

    Two questions, both asked: the anchored row must still exist with the
    anchored hash (so nothing before it was rewritten or removed), and the chain
    must reconcile (so nothing after it was edited either).
    """
    anchors = read_anchors(path)
    if not anchors:
        report = await verify(db)
        return AnchorReport(
            anchored_id=None,
            anchored_hash=None,
            checked=report.checked,
            intact=report.is_intact,
            reason="no anchor recorded — the chain is checked, but nothing outside the "
            "database vouches for it, so a full rewrite would pass",
        )
    last = anchors[-1]
    anchored_id = int(last.get("audit_id", 0))
    anchored_hash = str(last.get("row_hash", ""))

    row = (
        await db.execute(select(AuditLog.row_hash).where(AuditLog.id == anchored_id))
    ).scalar_one_or_none()
    if row is None:
        report = await verify(db)
        return AnchorReport(
            anchored_id=anchored_id,
            anchored_hash=anchored_hash,
            checked=report.checked,
            intact=False,
            reason=f"anchored row {anchored_id} is gone from the trail",
        )
    if str(row) != anchored_hash:
        return AnchorReport(
            anchored_id=anchored_id,
            anchored_hash=anchored_hash,
            checked=0,
            intact=False,
            reason=f"row {anchored_id} no longer hashes to the anchored value — the trail was rewritten",
        )

    report = await verify(db)
    if not report.is_intact:
        assert report.first_break is not None
        return AnchorReport(
            anchored_id=anchored_id,
            anchored_hash=anchored_hash,
            checked=report.checked,
            intact=False,
            reason=f"chain breaks at row {report.first_break.audit_id}: {report.first_break.reason}",
        )
    return AnchorReport(
        anchored_id=anchored_id,
        anchored_hash=anchored_hash,
        checked=report.checked,
        intact=True,
    )
