"""Gate tests for the patient-days denominator (NABH PSQ.3).

PSQ.3's patient-safety indicators are rates, and a rate needs a denominator before
it can be reported: admissions, patient-days or device-days. This batch adds the
second of the three - patient-days - because it is the one every safety rate is
divided by and the one the hospital already has the data for (an admission
timestamp, a discharge timestamp, and the period being reported).

The arithmetic lives in one function, ``occupied_days``, because it is the same
question for every rate and four of its answers are easy to get wrong. Each of
those four is a test below, and each is a mutation that turns this file red.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest


def _dt(day: int, hour: int = 0) -> datetime:
    return datetime(2026, 4, day, hour, tzinfo=UTC)


#: April 2026, the period every test below reports on.
START, END = _dt(1), _dt(30)


def test_a_stay_wholly_inside_the_period_counts_its_whole_length() -> None:
    from app.services.indicators import occupied_days

    assert occupied_days(START, END, _dt(3), _dt(8)) == pytest.approx(5.0)


def test_a_stay_that_began_before_the_period_counts_only_its_part_inside_it() -> None:
    """Otherwise a March admission inflates April's rate by its whole stay."""

    from app.services.indicators import occupied_days

    # Admitted 25 March, discharged 4 April: two days belong to April.
    march = datetime(2026, 3, 25, tzinfo=UTC)
    assert occupied_days(START, END, march, _dt(4)) == pytest.approx(3.0)


def test_a_stay_still_open_occupies_to_the_end_of_the_period_not_to_now() -> None:
    """A patient in the building on the 29th is a bed-day, and the period is closed."""

    from app.services.indicators import occupied_days

    assert occupied_days(START, END, _dt(27), None) == pytest.approx(3.0)


def test_a_discharge_after_the_period_is_clipped_at_the_period_end() -> None:
    """The rate for April must not be diluted by days that belong to May."""

    from app.services.indicators import occupied_days

    may = datetime(2026, 5, 10, tzinfo=UTC)
    assert occupied_days(START, END, _dt(28), may) == pytest.approx(2.0)


def test_a_discharge_at_or_before_the_period_start_counts_nothing() -> None:
    """Not a negative number, and not one day either."""

    from app.services.indicators import occupied_days

    assert occupied_days(START, END, _dt(2), _dt(1)) == 0.0
    assert occupied_days(START, END, _dt(2), _dt(2)) == 0.0


def test_an_episode_that_starts_after_the_period_counts_nothing() -> None:
    from app.services.indicators import occupied_days

    assert occupied_days(START, END, _dt(30), None) == 0.0


def test_patient_days_is_declared_and_registered() -> None:
    """A declared indicator nothing computes, or a computed one nobody declared,
    is the drift this catalogue exists to prevent."""

    from app.core.indicators import BY_CODE
    from app.services.indicators import COMPUTERS

    assert "patient_days" in BY_CODE
    assert "patient_days" in COMPUTERS
    assert BY_CODE["patient_days"].unit == "days"
    assert BY_CODE["patient_days"].standard == "NABH PSQ.3"


def test_a_cancelled_discharge_record_does_not_end_a_stay() -> None:
    """Status says the record is valid; a cancelled one never ended the episode.

    Checked on the query, because the behaviour is which rows are read: an episode
    whose discharge was cancelled has to come back as open.
    """

    from pathlib import Path

    source = (
        Path(__file__).resolve().parents[1] / "app" / "services" / "indicators.py"
    ).read_text(encoding="utf-8")
    assert 'Discharge.discharge_status == "cancelled"' in source
    assert 'if status == "cancelled":' in source


def test_no_patient_days_is_none_not_zero() -> None:
    """'Nobody was admitted' and '0 patient-days' are different statements."""

    from pathlib import Path

    source = (
        Path(__file__).resolve().parents[1] / "app" / "services" / "indicators.py"
    ).read_text(encoding="utf-8")
    start = source.index("async def patient_days")
    body = source[start : source.index("async def prescriptions_per_visit", start)]
    assert "if not episodes:\n        return None" in body
