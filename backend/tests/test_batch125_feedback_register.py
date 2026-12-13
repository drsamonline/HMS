"""Gate tests for batch B125: the feedback and complaints register, and patient experience.

`docs/NABH-PSQ3.md` ranks what would move each PSQ.3 family, cheapest first. Its fourth
item was "feedback and complaints register - one table", and patient experience was the
one family holding no data at all: nothing in HHMS recorded what a patient thought.

The rules this batch exists to hold:

* **No ratings is ``None``, not ``0.0``.** A register nobody rated is not a ward that
  scored zero.
* **The mean is over the rows that carried a rating.** An unrated complaint is not a
  zero and must not be averaged as one.
* **No complaints received is ``None``, not ``0%`` resolved.**
* **A resolution is counted in the month it was closed**, not the month the complaint
  arrived - and the rate can therefore read above 100 when a backlog is cleared.
* **A complaint carries a category and nothing else does.**
* **Resolved means resolved on a date and by somebody**, and a resolution cannot
  precede the feedback it answers.
* **The rating is a point on the declared scale, or nothing at all.**
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

MONTH_START = datetime(2026, 11, 1, tzinfo=UTC)
MONTH_END = datetime(2026, 12, 1, tzinfo=UTC)


def _day(offset: float) -> datetime:
    return MONTH_START + timedelta(days=offset)


# ------------------------------------------------------------------ satisfaction
def test_satisfaction_is_the_mean_of_the_ratings_given() -> None:
    from app.services.indicators import satisfaction_mean

    assert satisfaction_mean([5, 3]) == 4.0


def test_satisfaction_over_no_ratings_is_unavailable_not_zero() -> None:
    from app.services.indicators import satisfaction_mean

    assert satisfaction_mean([]) is None


def test_satisfaction_rounds_to_two_places() -> None:
    from app.services.indicators import satisfaction_mean

    assert satisfaction_mean([5, 4, 4]) == 4.33


def test_satisfaction_is_not_dragged_down_by_unrated_rows() -> None:
    from app.services.indicators import satisfaction_mean

    # The caller passes only the ratings; an unrated complaint contributes nothing,
    # and the figure is the mean of the two ratings given, not two of four rows.
    assert satisfaction_mean([5, 5]) == 5.0


# ------------------------------------------------------------------ the counts
def _row(offset: float, kind: str):
    return (_day(offset), kind)


def test_the_feedback_count_takes_every_type() -> None:
    from app.services.indicators import count_feedback

    rows = [_row(1, "complaint"), _row(2, "compliment"), _row(3, "suggestion")]
    assert count_feedback(rows, MONTH_START, MONTH_END) == 3


def test_the_complaint_count_takes_complaints_and_nothing_else() -> None:
    from app.services.indicators import count_feedback

    rows = [_row(1, "complaint"), _row(2, "compliment"), _row(3, "complaint")]
    assert count_feedback(rows, MONTH_START, MONTH_END, types=("complaint",)) == 2


def test_feedback_outside_the_period_is_not_this_months_feedback() -> None:
    from app.services.indicators import count_feedback

    rows = [_row(-1, "complaint"), _row(1, "complaint"), _row(40, "complaint")]
    assert count_feedback(rows, MONTH_START, MONTH_END) == 1


def test_the_period_is_half_open_so_a_row_at_the_end_is_next_months() -> None:
    from app.services.indicators import count_feedback

    rows = [_row(0, "complaint"), (_day(30), "complaint")]
    assert count_feedback(rows, MONTH_START, MONTH_END) == 1


def test_an_inverted_period_counts_no_feedback() -> None:
    from app.services.indicators import count_feedback

    assert count_feedback([_row(1, "complaint")], MONTH_END, MONTH_START) == 0


def test_no_rows_count_as_zero_feedback() -> None:
    from app.services.indicators import count_feedback

    assert count_feedback([], MONTH_START, MONTH_END) == 0


# ------------------------------------------------------------------ resolutions
def test_a_resolution_inside_the_period_is_counted() -> None:
    from app.services.indicators import count_resolutions

    assert count_resolutions([_day(10), _day(20)], MONTH_START, MONTH_END) == 2


def test_a_resolution_outside_the_period_is_not_this_months_resolution() -> None:
    from app.services.indicators import count_resolutions

    assert count_resolutions([_day(-2), _day(35)], MONTH_START, MONTH_END) == 0


def test_an_inverted_period_counts_no_resolutions() -> None:
    from app.services.indicators import count_resolutions

    assert count_resolutions([_day(10)], MONTH_END, MONTH_START) == 0


# ------------------------------------------------------------------ the rate
def test_the_rate_is_resolved_over_received() -> None:
    from app.services.indicators import resolution_rate

    assert resolution_rate(4, 2) == 50.0


def test_the_rate_over_no_complaints_is_unavailable_not_zero() -> None:
    from app.services.indicators import resolution_rate

    assert resolution_rate(0, 0) is None


def test_the_rate_can_read_above_a_hundred_when_a_backlog_is_cleared() -> None:
    from app.services.indicators import resolution_rate

    # Two complaints arrived this month and three were closed, one of them from an
    # earlier month. 150% is the honest figure: the two halves count different events.
    assert resolution_rate(2, 3) == 150.0


def test_the_rate_rounds_to_two_places() -> None:
    from app.services.indicators import resolution_rate

    assert resolution_rate(3, 1) == 33.33


# ------------------------------------------------------------------ against a database
async def _seed(session) -> None:
    """Two complaints and a rated compliment, one complaint resolved in the month."""

    from app.models.feedback import Feedback
    from app.models.user import User

    now = MONTH_START
    user = User(
        username="qa-feedback",
        password_hash="x",
        full_name="QA Feedback",
        created_at=now,
        updated_at=now,
    )
    session.add(user)
    await session.flush()
    session.add_all(
        [
            Feedback(
                feedback_type="complaint",
                channel="in_person",
                complaint_category="waiting_time",
                received_at=_day(1),
                status="resolved",
                resolved_at=_day(4),
                resolved_by=user.id,
            ),
            Feedback(
                feedback_type="complaint",
                channel="box",
                complaint_category="cleanliness",
                received_at=_day(6),
                status="open",
            ),
            Feedback(
                feedback_type="compliment",
                channel="email",
                rating=4,
                received_at=_day(8),
            ),
        ]
    )
    await session.commit()


def _scenario(seed: bool):
    """Run one async scenario against an in-memory database and return its result."""

    def run(callback):
        import app.models  # noqa: F401
        from app.models.base import Base
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        async def scenario():
            engine = create_async_engine("sqlite+aiosqlite:///:memory:")
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            factory = async_sessionmaker(engine, expire_on_commit=False)
            async with factory() as session:
                if seed:
                    await _seed(session)
                value = await callback(session)
            await engine.dispose()
            return value

        return asyncio.run(scenario())

    return run


def test_against_a_database_satisfaction_is_read_from_the_register() -> None:
    from app.services.indicators import patient_satisfaction

    run = _scenario(seed=True)
    assert run(lambda s: patient_satisfaction(s, MONTH_START, MONTH_END)) == 4.0


def test_against_an_empty_database_satisfaction_is_unavailable_not_zero() -> None:
    from app.services.indicators import patient_satisfaction

    run = _scenario(seed=False)
    assert run(lambda s: patient_satisfaction(s, MONTH_START, MONTH_END)) is None


def test_against_a_database_the_complaints_are_counted_and_compliments_are_not() -> None:
    from app.services.indicators import complaints_received

    run = _scenario(seed=True)
    assert run(lambda s: complaints_received(s, MONTH_START, MONTH_END)) == 2


def test_against_a_database_the_resolutions_are_counted_by_their_own_date() -> None:
    from app.services.indicators import complaints_resolved

    run = _scenario(seed=True)
    assert run(lambda s: complaints_resolved(s, MONTH_START, MONTH_END)) == 1


def test_against_a_database_the_rate_reads_the_register() -> None:
    from app.services.indicators import complaint_resolution_rate

    run = _scenario(seed=True)
    # Two received, one closed: 50%.
    assert run(lambda s: complaint_resolution_rate(s, MONTH_START, MONTH_END)) == 50.0


def test_against_a_database_a_complaint_closed_after_the_period_is_not_counted() -> None:
    from app.models.feedback import Feedback
    from app.services.indicators import complaints_resolved

    async def seed_late(session) -> None:
        from app.models.user import User

        user = User(
            username="qa-late",
            password_hash="x",
            full_name="QA Late",
            created_at=MONTH_START,
            updated_at=MONTH_START,
        )
        session.add(user)
        await session.flush()
        session.add(
            Feedback(
                feedback_type="complaint",
                channel="phone",
                complaint_category="billing",
                received_at=_day(2),
                status="resolved",
                resolved_at=_day(40),
                resolved_by=user.id,
            )
        )
        await session.commit()

    import app.models  # noqa: F401
    from app.models.base import Base
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            await seed_late(session)
            value = await complaints_resolved(session, MONTH_START, MONTH_END)
        await engine.dispose()
        return value

    assert asyncio.run(scenario()) == 0


# ------------------------------------------------------------------ the schema
def _check_sql(name: str) -> str:
    from app.models.feedback import Feedback

    for constraint in Feedback.__table__.constraints:
        if constraint.name == name:
            return str(constraint.sqltext)
    raise AssertionError(f"no check constraint named {name}")


def test_a_complaint_must_carry_a_category() -> None:
    assert "complaint" in _check_sql("ck_Feedback_complaint_has_category")


def test_the_rating_is_pinned_to_the_declared_scale() -> None:
    sql = _check_sql("ck_Feedback_rating_on_scale")
    assert "BETWEEN 1 AND 5" in sql


def test_the_vocabularies_are_pinned_by_check_constraints() -> None:
    assert "'compliment'" in _check_sql("ck_Feedback_type_known")
    assert "'box'" in _check_sql("ck_Feedback_channel_known")
    assert "'resolved'" in _check_sql("ck_Feedback_status_known")
    assert "'waiting_time'" in _check_sql("ck_Feedback_category_known")


def _insert_rejected(**overrides) -> str:
    """Try to insert one feedback row and return the error the database raised."""

    async def scenario() -> str:
        import app.models  # noqa: F401
        from app.models.base import Base
        from app.models.feedback import Feedback
        from app.models.user import User
        from sqlalchemy.exc import IntegrityError
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            now = _day(0)
            user = User(
                username="qa-resolver",
                password_hash="x",
                full_name="QA Resolver",
                created_at=now,
                updated_at=now,
            )
            session.add(user)
            await session.flush()
            fields = {
                "feedback_type": "complaint",
                "channel": "in_person",
                "complaint_category": "staff_behaviour",
                "rating": None,
                "received_at": _day(2),
                "status": "open",
                "resolved_at": None,
                "resolved_by": None,
            }
            fields.update(overrides)
            session.add(Feedback(**fields))
            try:
                await session.commit()
            except IntegrityError as error:
                await session.rollback()
                await engine.dispose()
                return str(error.orig)
        await engine.dispose()
        return ""

    return asyncio.run(scenario())


def test_the_database_accepts_a_well_formed_complaint() -> None:
    # The control: if this row were refused, every refusal test below would pass for
    # the wrong reason.
    assert _insert_rejected() == ""


def test_the_database_refuses_a_complaint_with_no_category() -> None:
    error = _insert_rejected(complaint_category=None)
    assert error, "the database accepted a complaint nobody classified"


def test_the_database_refuses_a_compliment_carrying_a_complaint_category() -> None:
    error = _insert_rejected(feedback_type="compliment")
    assert error, "the database accepted a compliment filed as a complaint"


def test_the_database_accepts_a_compliment_with_no_category_and_a_rating() -> None:
    assert (
        _insert_rejected(feedback_type="compliment", complaint_category=None, rating=5)
        == ""
    )


def test_the_database_refuses_a_rating_below_the_scale() -> None:
    error = _insert_rejected(rating=0)
    assert error, "the database accepted a rating of zero"


def test_the_database_refuses_a_rating_above_the_scale() -> None:
    error = _insert_rejected(rating=6)
    assert error, "the database accepted a rating of six"


def test_the_database_refuses_a_resolution_with_no_date() -> None:
    error = _insert_rejected(status="resolved")
    assert error, "the database accepted 'resolved' with no date"


def test_the_database_refuses_a_resolution_date_on_an_open_row() -> None:
    error = _insert_rejected(resolved_at=_day(3))
    assert error, "the database accepted a resolved-at date on an open row"


def test_the_database_refuses_a_resolution_with_no_resolver() -> None:
    error = _insert_rejected(status="resolved", resolved_at=_day(3))
    assert error, "the database accepted a resolution nobody answered"


def test_the_database_refuses_a_resolution_before_the_feedback() -> None:
    # resolved_at before received_at, with a real resolver supplied by the caller.
    error = _insert_rejected(
        status="resolved", resolved_at=_day(-1), resolved_by=1, rating=None
    )
    assert error, "the database accepted a resolution dated before the complaint"


def test_the_database_refuses_feedback_naming_both_an_admission_and_a_visit() -> None:
    error = _insert_rejected(admission_id=1, visit_id=1)
    assert error, "the database accepted feedback about two episodes at once"


def test_the_database_refuses_an_unknown_feedback_type() -> None:
    error = _insert_rejected(feedback_type="vibes")
    assert error, "the database accepted a feedback type nobody declared"


def test_the_database_refuses_an_unknown_channel() -> None:
    error = _insert_rejected(channel="telepathy")
    assert error, "the database accepted a channel nobody declared"


# ------------------------------------------------------------------ the migration
def test_the_migration_is_the_new_head() -> None:
    import importlib.util
    from pathlib import Path

    path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0051_feedback_register.py"
    )
    spec = importlib.util.spec_from_file_location("migration_0051", path)
    assert spec and spec.loader
    namespace = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(namespace)
    assert namespace.revision == "0051_feedback_register"
    assert namespace.down_revision == "0050_consent_register"


# ------------------------------------------------------------------ the spine
def test_the_spine_carries_the_four_experience_indicators() -> None:
    from app.core.indicators import BY_CODE, INDICATORS

    assert len(INDICATORS) == 43  # B127 added ssi_rate
    for code in (
        "patient_satisfaction",
        "complaints_received",
        "complaints_resolved",
        "complaint_resolution_rate",
    ):
        assert code in BY_CODE
        assert BY_CODE[code].group == "experience"
        assert BY_CODE[code].numerator.strip()
        assert BY_CODE[code].denominator.strip()


def test_the_experience_family_now_holds_its_data() -> None:
    from app.core.psq3 import PSQ3_FAMILIES

    families = {family.code: family for family in PSQ3_FAMILIES}
    experience = families["experience"]
    assert experience.data_held is True
    assert experience.missing_data is None
    assert "patient_satisfaction" in experience.served_by
    assert "complaint_resolution_rate" in experience.served_by


def test_every_indicator_has_a_computer() -> None:
    from app.core.indicators import INDICATORS
    from app.services.indicators import COMPUTERS

    missing = [indicator.code for indicator in INDICATORS if indicator.code not in COMPUTERS]
    assert missing == []
