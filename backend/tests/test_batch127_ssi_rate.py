"""Gate tests for batch B127: the `ssi` site, and the last PSQ.3 infection indicator.

B126 gave the infection family the denominator a surgical site infection divides by -
`theatre_cases`, the operations that actually ran - and left the family saying, in its
own words, that `InfectionEvent.site` had no `ssi` value. This batch closes that: the
site is in the vocabulary, the database refuses any site that is not, and `ssi_rate`
divides the register's `ssi` cases by the procedures performed.

The rules this batch exists to hold:

* **The site vocabulary is a database rule, not a convention.** A site string no rate
  selects would sit in the register and never appear in any indicator.
* **SSI divides by procedures, not by device-days**, so it is declared outside
  `INFECTION_RATES` where no caller can divide it by a device nobody was on.
* **No procedures is ``None``, not ``0%``.** A theatre list that was never kept is not
  a hospital that operated on nobody.
* **A real zero is ``0.0``.** Procedures performed and no infection is exactly the
  number a hospital wants to see.
* **The infection family is complete**, and says so rather than hedging.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

MONTH_START = datetime(2026, 11, 1, tzinfo=UTC)
MONTH_END = datetime(2026, 12, 1, tzinfo=UTC)


def _day(offset: float) -> datetime:
    return MONTH_START + timedelta(days=offset)


# ------------------------------------------------------------------ what is declared
def test_the_site_is_recordable_and_has_no_device() -> None:
    from app.models.infection_event import INFECTION_SITE_DEVICES

    assert "ssi" in INFECTION_SITE_DEVICES
    # None, not a made-up device: a wound is opened by an operation, not by a line.
    assert INFECTION_SITE_DEVICES["ssi"] is None


def test_the_site_is_not_in_the_device_rate_table() -> None:
    """A rate with a denominator nobody can count is a number nobody can check."""

    from app.services.indicators import INFECTION_RATES, SSI_SITE

    assert SSI_SITE == "ssi"
    assert "ssi" not in INFECTION_RATES
    # Every device rate still names a device-day column the module can read.
    from app.services.indicators import _DEVICE_COLUMNS

    for column in INFECTION_RATES.values():
        assert column in _DEVICE_COLUMNS


def test_the_indicator_is_declared_with_its_own_denominator() -> None:
    from app.core.indicators import BY_CODE

    indicator = BY_CODE["ssi_rate"]
    assert indicator.unit == "per_100_procedures"
    assert "per 100" in indicator.denominator
    assert "ssi" in indicator.numerator
    assert indicator.standard == "NABH PSQ.3"
    assert indicator.group == "safety"


def test_the_rate_is_computed_and_exported() -> None:
    from app.services import indicators

    assert "ssi_rate" in indicators.COMPUTERS
    assert "ssi_rate" in indicators.__all__
    assert "procedure_associated_rate" in indicators.__all__
    assert "SSI_SITE" in indicators.__all__


def test_the_infection_family_now_serves_all_five_indicators() -> None:
    from app.core.psq3 import PSQ3_FAMILIES

    infection = next(family for family in PSQ3_FAMILIES if family.code == "infection")
    assert infection.data_held is True
    assert infection.missing_data is None
    assert set(infection.served_by) == {
        "vap_rate",
        "cauti_rate",
        "bsi_rate",
        "ssi_rate",
        "hand_hygiene_compliance",
    }


# ------------------------------------------------------------------ the arithmetic
def test_no_procedures_is_unavailable_not_a_perfect_record() -> None:
    from app.services.indicators import procedure_associated_rate

    assert procedure_associated_rate(0, 0) is None
    # A case recorded against zero exposure is a data problem for a person, not a rate.
    assert procedure_associated_rate(3, 0) is None
    assert procedure_associated_rate(3, None) is None


def test_procedures_and_no_infection_is_a_real_zero() -> None:
    from app.services.indicators import procedure_associated_rate

    assert procedure_associated_rate(0, 40) == 0.0


def test_the_rate_is_per_hundred_procedures() -> None:
    from app.services.indicators import procedure_associated_rate

    assert procedure_associated_rate(2, 40) == 5.0
    assert procedure_associated_rate(1, 3) == 33.33


# ------------------------------------------------------------------ against a database
def _scenario(callback, seed=None):
    """Run one async scenario against an in-memory database and return its result."""

    def run():
        import app.models  # noqa: F401
        from app.models.base import Base
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        async def scenario():
            engine = create_async_engine("sqlite+aiosqlite:///:memory:")
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            factory = async_sessionmaker(engine, expire_on_commit=False)
            async with factory() as session:
                if seed is not None:
                    await seed(session)
                value = await callback(session)
            await engine.dispose()
            return value

        return asyncio.run(scenario())

    return run


def _infection(site: str, onset: datetime):
    from app.models.infection_event import InfectionEvent

    return InfectionEvent(
        admission_id=1,
        site=site,
        organism=None,
        onset_date=onset,
        recorded_by=1,
    )


def _performed(start: datetime):
    from app.models.theatre_case import TheatreCase

    return TheatreCase(
        patient_id=1,
        admission_id=None,
        theatre="Theatre 1",
        procedure="Incision and drainage",
        scheduled_start=start,
        scheduled_end=start + timedelta(hours=1),
        actual_start=start,
        actual_end=start + timedelta(hours=1),
        status="performed",
        cancellation_reason=None,
    )


async def _seed_three_procedures_one_infection(session) -> None:
    """Three operations that ran in the month, and one surgical site infection.

    Two more register rows must not reach the numerator: one at another site, and one
    whose onset is in the previous month.
    """

    session.add_all(
        [
            _performed(_day(1).replace(hour=9)),
            _performed(_day(2).replace(hour=9)),
            _performed(_day(3).replace(hour=9)),
            _infection("ssi", _day(5)),
            _infection("vap", _day(6)),
            _infection("ssi", _day(-6)),
        ]
    )
    await session.commit()


def test_three_procedures_and_one_infection_is_33_33_per_100() -> None:
    from app.services.indicators import ssi_rate

    async def check(session):
        return await ssi_rate(session, MONTH_START, MONTH_END)

    assert _scenario(check, _seed_three_procedures_one_infection)() == 33.33


def test_an_infection_with_no_theatre_list_is_unavailable() -> None:
    from app.services.indicators import ssi_rate

    async def seed(session) -> None:
        session.add(_infection("ssi", _day(5)))
        await session.commit()

    async def check(session):
        return await ssi_rate(session, MONTH_START, MONTH_END)

    assert _scenario(check, seed)() is None


def test_a_site_outside_the_vocabulary_is_refused_by_the_database() -> None:
    async def seed(session) -> None:
        session.add(_infection("banana", _day(5)))
        await session.commit()

    async def check(session):
        return "accepted"

    import pytest
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError):
        _scenario(check, seed)()


# ------------------------------------------------------------------ the migration
def _migration_namespace() -> dict:
    import runpy
    from pathlib import Path

    path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0053_ssi_site_vocabulary.py"
    )
    return runpy.run_path(str(path))


def test_the_migration_builds_on_the_theatre_list() -> None:
    namespace = _migration_namespace()

    assert namespace["revision"] == "0053_ssi_site_vocabulary"
    assert namespace["down_revision"] == "0052_theatre_list"


def test_the_rebuild_keeps_every_name_it_recreates() -> None:
    """A batch rebuild on SQLite reflects nothing: the copy carries the names.

    Without this, the unique key, the two foreign keys and the four indexes come back
    unnamed or missing and the schema drifts from the model silently.
    """

    namespace = _migration_namespace()
    table = namespace["_table"](with_check=True)

    checks = {c.name for c in table.constraints if c.__class__.__name__ == "CheckConstraint"}
    assert "ck_InfectionEvent_site_known" in checks
    uniques = {c.name for c in table.constraints if c.__class__.__name__ == "UniqueConstraint"}
    assert "uq_InfectionEvent_admission_id_site_onset_date" in uniques
    foreign_keys = {c.name for c in table.constraints if c.__class__.__name__ == "ForeignKeyConstraint"}
    assert foreign_keys == {
        "fk_infection_event_admission",
        "fk_infection_event_recorded_by",
    }
    assert {index.name for index in table.indexes} == {
        "ix_InfectionEvent_admission_id",
        "ix_InfectionEvent_site",
        "ix_InfectionEvent_onset_date",
        "ix_InfectionEvent_recorded_by",
    }


def test_the_source_definition_leaves_the_check_to_the_operation() -> None:
    """Declaring it in both places stores it twice - measured, before this test."""

    namespace = _migration_namespace()
    source = namespace["_table"](with_check=False)

    assert not [
        c for c in source.constraints if c.__class__.__name__ == "CheckConstraint"
    ]
