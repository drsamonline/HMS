"""Gate tests for batch B128: a rate is reported with the two halves it divides.

B127 closed the infection family by giving `ssi` a denominator. What it left open is
older and smaller and worse: `compute()` returns `value`, and nothing else. So a
dashboard shows `0.0` per 1,000 ventilator-days and a reader cannot tell a ward that
had no infection from a ward where nobody was ever on a ventilator - and
`count_infection_cases`'s own docstring has promised, since B121, that "the report
carries the case count and the exposure separately".

The rules this batch exists to hold:

* **The halves are reported, not just the quotient.** Every infection rate's report
  carries `cases`, `exposure`, the name of what the exposure counts, and the per-N
  the quotient is scaled by.
* **One read, so the quotient and its halves cannot disagree.** `compute()` derives
  the value from the same call that produced the parts; it does not run a second
  query and print the two beside each other.
* **`None` and `0.0` exposure stay distinguishable.** No census at all is `None`;
  a census that recorded nobody on the device is `0.0`. Both make the rate
  unavailable, and only the parts can tell a reader which happened.
* **Nothing else grows a `parts` key.** An indicator that is not a quotient over a
  countable exposure keeps the report shape it had.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

MONTH_START = datetime(2026, 11, 1, tzinfo=UTC)
MONTH_END = datetime(2026, 12, 1, tzinfo=UTC)

INFECTION_CODES = ("vap_rate", "cauti_rate", "bsi_rate", "ssi_rate")


def _day(offset: float) -> datetime:
    return MONTH_START + timedelta(days=offset)


# ------------------------------------------------------------------ what is declared
def test_the_parts_are_declared_for_exactly_the_infection_rates() -> None:
    from app.services.indicators import INFECTION_PARTS, INFECTION_RATES, SSI_SITE

    # One entry per site the register can hold a rate for, named as its indicator.
    assert set(INFECTION_PARTS) == {f"{site}_rate" for site in INFECTION_RATES} | {
        f"{SSI_SITE}_rate"
    }
    assert set(INFECTION_PARTS) == set(INFECTION_CODES)


def test_the_parts_are_exported_and_the_rate_functions_still_answer_a_float() -> None:
    from app.services import indicators

    assert "INFECTION_PARTS" in indicators.__all__
    for code in INFECTION_CODES:
        assert code in indicators.COMPUTERS


def test_the_quotient_is_scaled_by_the_denominator_it_actually_divides() -> None:
    from app.services.indicators import _rate_from_parts

    # Per 1,000 device-days.
    assert _rate_from_parts(
        {"cases": 2, "exposure": 1000, "exposure_name": "ventilator_days", "per": 1000}
    ) == 2.0
    # Per 100 procedures: the same two numbers, a different quotient.
    assert _rate_from_parts(
        {"cases": 2, "exposure": 1000, "exposure_name": "procedures", "per": 100}
    ) == 0.2


def test_no_exposure_is_unavailable_at_either_kind_of_none() -> None:
    from app.services.indicators import _rate_from_parts

    # The census was never kept.
    assert _rate_from_parts(
        {"cases": 3, "exposure": None, "exposure_name": "ventilator_days", "per": 1000}
    ) is None
    # The census was kept and nobody was on the device.
    assert _rate_from_parts(
        {"cases": 3, "exposure": 0.0, "exposure_name": "ventilator_days", "per": 1000}
    ) is None


def test_a_real_zero_is_still_zero() -> None:
    from app.services.indicators import _rate_from_parts

    assert _rate_from_parts(
        {"cases": 0, "exposure": 40.0, "exposure_name": "ventilator_days", "per": 1000}
    ) == 0.0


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


def _census(day: datetime, *, ventilator: bool = False, catheter: bool = False,
            central: bool = False):
    from app.models.device_day import DeviceDay

    return DeviceDay(
        admission_id=1,
        census_date=day,
        ventilator=ventilator,
        urinary_catheter=catheter,
        central_line=central,
        recorded_by=1,
        created_at=day,
        updated_at=day,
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


async def _seed_one_case_ten_ventilator_days(session) -> None:
    """One VAP case, and ten census days on a ventilator inside the month."""

    session.add(_infection("vap", _day(5)))
    for offset in range(10):
        session.add(_census(_day(offset), ventilator=True))
    await session.commit()


async def _seed_census_with_nobody_on_the_device(session) -> None:
    """A census that was kept, and one case recorded against nobody on the device."""

    session.add(_infection("vap", _day(5)))
    for offset in range(4):
        session.add(_census(_day(offset)))
    await session.commit()


async def _seed_one_case_and_no_census(session) -> None:
    session.add(_infection("vap", _day(5)))
    await session.commit()


async def _seed_three_procedures_one_ssi(session) -> None:
    session.add_all(
        [
            _performed(_day(1).replace(hour=9)),
            _performed(_day(2).replace(hour=9)),
            _performed(_day(3).replace(hour=9)),
            _infection("ssi", _day(5)),
        ]
    )
    await session.commit()


def test_the_report_carries_the_cases_and_the_exposure_beside_the_rate() -> None:
    from app.services.indicators import compute

    async def check(session):
        return await compute(session, "vap_rate", MONTH_START, MONTH_END)

    report = _scenario(check, _seed_one_case_ten_ventilator_days)()
    assert report["value"] == 100.0
    assert report["parts"] == {
        "cases": 1,
        "exposure": 10.0,
        "exposure_name": "ventilator_days",
        "per": 1000,
    }


def test_the_rate_is_the_quotient_of_the_parts_it_reports() -> None:
    """The anti-drift assertion: the two numbers cannot come from two moments."""

    from app.services.indicators import compute

    for seed, code in (
        (_seed_one_case_ten_ventilator_days, "vap_rate"),
        (_seed_three_procedures_one_ssi, "ssi_rate"),
    ):

        async def check(session, code=code):
            return await compute(session, code, MONTH_START, MONTH_END)

        report = _scenario(check, seed)()
        parts = report["parts"]
        expected = round(parts["per"] * parts["cases"] / parts["exposure"], 2)
        assert report["value"] == expected


def test_an_unkept_census_reports_the_cases_and_says_the_exposure_is_unknown() -> None:
    from app.services.indicators import compute

    async def check(session):
        return await compute(session, "vap_rate", MONTH_START, MONTH_END)

    report = _scenario(check, _seed_one_case_and_no_census)()
    assert report["value"] is None
    assert report["available"] is False
    # The case is not lost because the denominator is: a reader can see the data problem.
    assert report["parts"]["cases"] == 1
    assert report["parts"]["exposure"] is None


def test_a_kept_census_with_nobody_on_the_device_reports_zero_exposure() -> None:
    from app.services.indicators import compute

    async def check(session):
        return await compute(session, "vap_rate", MONTH_START, MONTH_END)

    report = _scenario(check, _seed_census_with_nobody_on_the_device)()
    assert report["value"] is None
    assert report["parts"]["exposure"] == 0.0
    # None and 0.0 are different statements, and the report keeps them apart.
    assert report["parts"]["exposure"] is not None


def test_the_surgical_site_rate_reports_procedures_and_a_per_hundred_scale() -> None:
    from app.services.indicators import compute

    async def check(session):
        return await compute(session, "ssi_rate", MONTH_START, MONTH_END)

    report = _scenario(check, _seed_three_procedures_one_ssi)()
    assert report["value"] == 33.33
    assert report["parts"] == {
        "cases": 1,
        "exposure": 3,
        "exposure_name": "procedures",
        "per": 100,
    }


def test_an_indicator_that_is_not_a_rate_keeps_the_report_it_had() -> None:
    from app.services.indicators import compute

    async def check(session):
        return await compute(session, "opd_footfall", MONTH_START, MONTH_END)

    report = _scenario(check)()
    assert "parts" not in report
    assert set(report) == {
        "code",
        "name",
        "numerator",
        "denominator",
        "unit",
        "standard",
        "group",
        "value",
        "available",
    }


def test_the_api_model_carries_the_parts_and_still_accepts_a_report_without_them() -> None:
    from app.api.v1.endpoints.indicators import IndicatorRead

    with_parts = IndicatorRead(
        code="vap_rate",
        name="VAP",
        numerator="n",
        denominator="d",
        unit="per_1000_device_days",
        standard="NABH PSQ.3",
        group="safety",
        value=100.0,
        available=True,
        parts={"cases": 1, "exposure": 10.0, "exposure_name": "ventilator_days", "per": 1000},
    )
    assert with_parts.parts["cases"] == 1

    without = IndicatorRead(
        code="opd_footfall",
        name="OPD footfall",
        numerator="n",
        denominator="count",
        unit="visits",
        standard="NABH AAC.5",
        group="activity",
        value=3.0,
        available=True,
    )
    assert without.parts is None


def test_compute_all_carries_parts_only_for_the_infection_family() -> None:
    from app.services.indicators import compute_all

    async def check(session):
        return await compute_all(session, MONTH_START, MONTH_END)

    rows = _scenario(check)()
    with_parts = {row["code"] for row in rows if "parts" in row}
    assert with_parts == set(INFECTION_CODES)
