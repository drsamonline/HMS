"""Gate tests for batch B130: a quotient is never filed without its two halves.

B128 gave every infection rate a `parts` report and B129 put it on the screen. What was
left was the two places that WRITE a rate out rather than display one:

* `indicators.series()` - the monthly trend behind `GET /indicators/{code}/series`.
  `SeriesPoint.parts` has carried the comment *"For a rate: the cases and the exposure
  it divides, when the indicator has them"* since it was written, and the loop that
  builds the points called `COMPUTERS[code]` and never sent one: the contract promised
  the halves and the producer always answered `None`. Measured on `main`: six months of
  `vap_rate`, every point `parts: null`.
* `compliance_return.monthly_return()` - the NCH return a hospital files. It read
  `COMPUTERS[code]` and took `value`, so any rate duty would go onto the filed document
  as a bare number.

The rules this batch exists to hold:

* **A trend point carries the halves it divides.** A rate point answers with `cases`,
  `exposure`, `exposure_name` and `per`, or it does not claim to be a rate point.
* **The value and the halves come from ONE read.** `compute()` supplies both, so a
  point cannot print a quotient beside a denominator from a different moment - the
  rule B128 set for the single-indicator report, now held month by month.
* **An unkept census is still a half.** A month with no `DeviceDay` rows answers
  `exposure: 0` and `value: None` - the denominator exists and is zero, which is a
  different fact from "the halves were not read".
* **Nothing else grows a `parts` key.** A count indicator's points are exactly the
  points they were before this batch.

WHY THE BEHAVIOUR TESTS BUILD A DATABASE. The defect is in what a rate point CONTAINS,
and that is only observable by running the producer against real rows. The harness is
B127's, unchanged: an in-memory SQLite database, the models created from metadata.
"""

from __future__ import annotations

import asyncio
import inspect
from datetime import UTC, datetime, timedelta
from pathlib import Path

MONTH_START = datetime(2026, 11, 1, tzinfo=UTC)
MONTH_END = datetime(2026, 12, 1, tzinfo=UTC)
#: `month_periods()` reports whole months ending with the month that CONTAINS `end`,
#: so the last day of November is the argument that asks for November.
NOVEMBER = datetime(2026, 11, 30, tzinfo=UTC)

ROOT = Path(__file__).resolve().parents[2]
RETURN_SERVICE = ROOT / "backend" / "app" / "services" / "compliance_return.py"
INDICATORS = ROOT / "backend" / "app" / "services" / "indicators.py"


def _day(offset: float) -> datetime:
    return MONTH_START + timedelta(days=offset)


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


def _census(day: datetime, *, ventilator: bool):
    from app.models.device_day import DeviceDay

    return DeviceDay(
        admission_id=1,
        census_date=day,
        ventilator=ventilator,
        urinary_catheter=False,
        central_line=False,
        recorded_by=1,
    )


def _infection(site: str, onset: datetime):
    from app.models.infection_event import InfectionEvent

    return InfectionEvent(
        admission_id=1,
        site=site,
        organism=None,
        onset_date=onset,
        recorded_by=1,
    )


async def _seed_two_ventilator_days_and_one_vap(session) -> None:
    """Two ventilator-days kept, and one VAP in the month.

    A third census row is off the ventilator: the census was kept and that patient was
    on nothing, which is a fact about the denominator, not a missing row.
    """

    session.add_all(
        [
            _census(_day(1), ventilator=True),
            _census(_day(2), ventilator=True),
            _census(_day(3), ventilator=False),
            _infection("vap", _day(5)),
        ]
    )
    await session.commit()


async def _seed_one_vap_and_no_census(session) -> None:
    """A VAP with no census at all: the numerator exists and the denominator does not."""

    session.add(_infection("vap", _day(5)))
    await session.commit()


# ------------------------------------------------------------------ the trend point
def test_a_rate_trend_point_carries_the_halves_it_divides() -> None:
    from app.services import indicators

    async def check(session):
        return await indicators.series(session, "vap_rate", NOVEMBER, months=1)

    points = _scenario(check, _seed_two_ventilator_days_and_one_vap)()
    assert len(points) == 1
    point = points[0]
    assert "parts" in point, "a rate point that answers no halves is the defect B130 closes"
    parts = point["parts"]
    assert parts["cases"] == 1
    assert parts["exposure"] == 2
    assert parts["exposure_name"] == "ventilator_days"
    assert parts["per"] == 1000


def test_the_trend_value_and_its_halves_come_from_one_read() -> None:
    """The quotient is the one its own halves give, not a second read of the register."""

    from app.services import indicators

    async def check(session):
        return await indicators.series(session, "vap_rate", NOVEMBER, months=1)

    point = _scenario(check, _seed_two_ventilator_days_and_one_vap)()[0]
    assert point["value"] == indicators._rate_from_parts(point["parts"])
    # 1 case / 2 ventilator-days, per 1,000 = 500.0 - the halves and the rate agree.
    assert point["value"] == 500.0


def test_an_unkept_census_is_a_missing_half_and_not_a_zero_one() -> None:
    """B120's rule, carried into the trend: no census rows is ``None``, not ``0``.

    The halves are still reported - the denominator was READ and found absent, which is
    a different fact from the halves never having been read at all.
    """

    from app.services import indicators

    async def check(session):
        return await indicators.series(session, "vap_rate", NOVEMBER, months=1)

    point = _scenario(check, _seed_one_vap_and_no_census)()[0]
    assert "parts" in point, "the denominator was read and found absent, not left unread"
    assert point["parts"]["exposure"] is None
    assert point["parts"]["cases"] == 1
    # Nothing to divide by: unavailable, which is not the same as a rate of zero.
    assert point["value"] is None
    assert point["available"] is False


def test_a_census_kept_with_nobody_on_the_device_is_a_real_zero_half() -> None:
    """The census was kept and the patient was on nothing: a real ``0`` denominator."""

    from app.services import indicators

    async def seed(session) -> None:
        session.add_all([_census(_day(1), ventilator=False), _infection("vap", _day(5))])
        await session.commit()

    async def check(session):
        return await indicators.series(session, "vap_rate", NOVEMBER, months=1)

    point = _scenario(check, seed)()[0]
    assert point["parts"]["exposure"] == 0.0
    assert point["parts"]["exposure"] is not None, "a kept census is not an unkept one"
    assert point["value"] is None
    assert point["available"] is False


def test_a_count_trend_point_grows_no_parts_key() -> None:
    """Only a rate has halves. A count must render exactly what it rendered before."""

    from app.services import indicators

    async def check(session):
        return await indicators.series(session, "reason_recorded", NOVEMBER, months=1)

    point = _scenario(check, _seed_two_ventilator_days_and_one_vap)()[0]
    assert "parts" not in point
    assert set(point) == {"start", "end", "value", "available"}


def test_the_trend_reads_each_month_through_compute() -> None:
    """One path for a rate, so the halves cannot be read by a second code path."""

    source = inspect.getsource(indicators_series())
    assert "await compute(db, code, start, finish)" in source
    assert "COMPUTERS[code]" not in source, "the trend must not read the value alone"


def indicators_series():
    from app.services import indicators

    return indicators.series


def test_the_series_schema_still_declares_parts() -> None:
    """The contract this batch honours, restated so it cannot be dropped quietly."""

    from app.api.v1.endpoints.indicators import SeriesPoint

    assert "parts" in SeriesPoint.model_fields
    assert SeriesPoint.model_fields["parts"].default is None


def test_the_series_endpoint_hands_the_points_to_the_schema() -> None:
    source = (ROOT / "backend" / "app" / "api" / "v1" / "endpoints" / "indicators.py").read_text(
        encoding="utf-8"
    )
    assert "SeriesPoint(**point)" in source


# ------------------------------------------------------------------ the filed return
def test_the_return_carries_the_halves_for_a_rate_duty() -> None:
    """A rate duty on the NCH return is filed with its exposure, not alone.

    The shipped return has no rate duty yet, so the behaviour is proven by putting one
    in the table the loop reads - which is the same code path a future duty takes.
    """

    from app.services import compliance_return

    original = compliance_return.NCH_RETURN
    compliance_return.NCH_RETURN = (
        ("vap", "Ventilator-associated pneumonia", "NABH PSQ.3", "vap_rate"),
    )
    try:

        async def check(session):
            return await compliance_return.monthly_return(session, MONTH_START, MONTH_END)

        report = _scenario(check, _seed_two_ventilator_days_and_one_vap)()
    finally:
        compliance_return.NCH_RETURN = original

    duty = report["duties"][0]
    assert duty["value"] == 500.0
    assert duty["parts"]["cases"] == 1
    assert duty["parts"]["exposure"] == 2
    assert duty["parts"]["exposure_name"] == "ventilator_days"


def test_the_return_grows_no_parts_key_for_a_count_duty() -> None:
    from app.services import compliance_return

    async def check(session):
        return await compliance_return.monthly_return(session, MONTH_START, MONTH_END)

    report = _scenario(check, _seed_two_ventilator_days_and_one_vap)()
    codes = [duty["code"] for duty in report["duties"]]
    assert codes == ["registration_number", "reason_recorded", "certificates_issued",
                     "adverse_events_reported"]
    for duty in report["duties"]:
        assert "parts" not in duty, f"{duty['code']} has no halves and must not claim one"


def test_the_return_reads_every_indicator_through_compute() -> None:
    source = RETURN_SERVICE.read_text(encoding="utf-8")
    assert "await indicators.compute(db, indicator_code, start, end)" in source
    assert "COMPUTERS[indicator_code]" not in source
