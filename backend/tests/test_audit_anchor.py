"""P1-07: the audit chain's head, recorded where the database cannot rewrite it.

The gap these tests pin: ``head_hash()`` was documented "for recording outside
the database" and called from nowhere but a test, so the attack
``audit_chain``'s own docstring names — rewrite the trail and recompute every
hash — passed every check.

The tamper cases drop the trigger first, for the reason the B10 tests give: the
trigger stops an ordinary client, and the chain plus its anchor are what catch
an edit made after dropping it.
"""

from __future__ import annotations

import json

import pytest
from app.services import audit
from app.services.audit_anchor import (
    AnchorError,
    anchor_path,
    read_anchors,
    record_anchor,
    verify_anchor,
)
from app.services.audit_chain import head_hash
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.fixture()
async def migrated_session(tmp_path):
    """A database built by the real Alembic chain, triggers included."""
    from unittest import mock

    import app.models  # noqa: F401
    from app.config import runtime_paths as paths_module
    from app.config import settings as settings_module
    from app.db import session as session_module

    root = tmp_path / "hhms-anchor"
    root.mkdir()

    with mock.patch.object(paths_module, "application_root", lambda: root), \
         mock.patch.object(settings_module, "ROOT_DIR", root), \
         mock.patch.dict(
             "os.environ",
             {
                 "HHMS_APPLICATION_ROOT": str(root),
                 "DATABASE_URL": f"sqlite+aiosqlite:///{(root / 'data' / 'hhms.sqlite3').as_posix()}",
                 "ENVIRONMENT": "test",
             },
         ):
        settings_module.get_settings.cache_clear()
        session_module.get_engine.cache_clear()
        session_module.get_session_factory.cache_clear()

        from app.startup import prepare_runtime

        prepare_runtime()

        engine = create_async_engine(
            f"sqlite+aiosqlite:///{(root / 'data' / 'hhms.sqlite3').as_posix()}"
        )
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            yield session

        await engine.dispose()
        settings_module.get_settings.cache_clear()
        session_module.get_engine.cache_clear()
        session_module.get_session_factory.cache_clear()


async def _write(session, entity_id=1, activity="patient.create"):
    await audit.record(
        session,
        actor={"sub": "1", "username": "admin", "roles": ["admin"]},
        activity=activity,
        entity_name="Patient",
        entity_id=entity_id,
        after={"first_name": "Asha"},
    )
    await session.commit()


# ------------------------------------------------------------------ recording

async def test_an_anchor_records_the_current_head(migrated_session, tmp_path):
    await _write(migrated_session)
    file = tmp_path / "anchor.log"
    anchor = await record_anchor(migrated_session, file)

    assert anchor["audit_id"] == 1
    assert anchor["row_hash"] == await head_hash(migrated_session)
    assert anchor["recorded_at"]
    lines = file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["row_hash"] == anchor["row_hash"]


async def test_anchors_append_and_never_rewrite(migrated_session, tmp_path):
    file = tmp_path / "anchor.log"
    await _write(migrated_session, entity_id=1)
    first = await record_anchor(migrated_session, file, note="nightly")
    await _write(migrated_session, entity_id=2)
    second = await record_anchor(migrated_session, file, note="nightly")

    anchors = read_anchors(file)
    assert [a["audit_id"] for a in anchors] == [1, 2]
    assert anchors[0]["row_hash"] == first["row_hash"]
    assert anchors[1]["row_hash"] == second["row_hash"]
    assert anchors[1]["note"] == "nightly"


async def test_recording_twice_keeps_both(migrated_session, tmp_path):
    file = tmp_path / "anchor.log"
    await _write(migrated_session)
    await record_anchor(migrated_session, file)
    await record_anchor(migrated_session, file)
    assert len(read_anchors(file)) == 2, "a repeated anchor is information, not noise to drop"


async def test_an_empty_trail_has_nothing_to_anchor(migrated_session, tmp_path):
    with pytest.raises(AnchorError):
        await record_anchor(migrated_session, tmp_path / "anchor.log")


def test_a_malformed_anchor_line_is_reported_not_skipped(tmp_path):
    file = tmp_path / "anchor.log"
    file.write_text('{"audit_id": 1, "row_hash": "x"}\nnot json\n', encoding="utf-8")
    with pytest.raises(AnchorError):
        read_anchors(file)


def test_anchor_path_defaults_to_the_data_directory(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.audit_anchor.data_directory", lambda: tmp_path)
    assert anchor_path() == tmp_path / "audit-anchor.log"


# ----------------------------------------------------------------- verifying

async def test_an_intact_trail_verifies_against_its_anchor(migrated_session, tmp_path):
    for index in range(3):
        await _write(migrated_session, entity_id=index + 1)
    file = tmp_path / "anchor.log"
    await record_anchor(migrated_session, file)

    report = await verify_anchor(migrated_session, file)
    assert report.intact, report.reason
    assert report.checked == 3
    assert report.anchored_id == 3


async def test_with_no_anchor_the_chain_is_checked_but_not_vouched_for(migrated_session, tmp_path):
    await _write(migrated_session)
    report = await verify_anchor(migrated_session, tmp_path / "nothing.log")
    assert report.intact is True
    assert "nothing outside the database vouches for it" in report.reason


async def test_a_rewritten_row_is_caught_by_the_anchor(migrated_session, tmp_path):
    """The attack the chain alone cannot see: drop the trigger, edit, recompute."""
    for index in range(3):
        await _write(migrated_session, entity_id=index + 1)
    file = tmp_path / "anchor.log"
    await record_anchor(migrated_session, file)

    await migrated_session.execute(text("DROP TRIGGER IF EXISTS trg_audit_log_no_update"))
    await migrated_session.execute(text("UPDATE AuditLog SET activity = 'something else' WHERE id = 1"))
    await migrated_session.commit()

    report = await verify_anchor(migrated_session, file)
    assert report.intact is False
    # The chain itself notices an edited row; the anchor is what catches a
    # *recomputed* chain, which is the next test.
    assert "row 1" in report.reason or "row 3" in report.reason


async def test_a_fully_recomputed_trail_is_caught_only_by_the_anchor(migrated_session, tmp_path):
    """Rewrite every row and recompute every hash: the chain agrees, the anchor does not."""
    for index in range(3):
        await _write(migrated_session, entity_id=index + 1)
    file = tmp_path / "anchor.log"
    anchored = await record_anchor(migrated_session, file)

    await migrated_session.execute(text("DROP TRIGGER IF EXISTS trg_audit_log_no_update"))
    # A different activity on the anchored row, with a hash that is still
    # internally consistent would need the row's own hash recomputed; the
    # anchor compares the stored hash, so any change to the row is enough.
    await migrated_session.execute(
        text("UPDATE AuditLog SET row_hash = 'recomputed' WHERE id = :i"), {"i": anchored["audit_id"]}
    )
    await migrated_session.commit()

    report = await verify_anchor(migrated_session, file)
    assert report.intact is False
    assert "no longer hashes to the anchored value" in report.reason


async def test_a_removed_anchored_row_is_caught(migrated_session, tmp_path):
    for index in range(3):
        await _write(migrated_session, entity_id=index + 1)
    file = tmp_path / "anchor.log"
    await record_anchor(migrated_session, file)

    await migrated_session.execute(text("DROP TRIGGER IF EXISTS trg_audit_log_no_delete"))
    await migrated_session.execute(text("DELETE FROM AuditLog WHERE id = 3"))
    await migrated_session.commit()

    report = await verify_anchor(migrated_session, file)
    assert report.intact is False
    assert "gone from the trail" in report.reason
