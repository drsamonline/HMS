"""Gate tests for batch B131: the return a hospital files is now a document it can print.

B130 put the NCH return's figures into one payload. What was still true on `main` was
worse than a wording gap: the return had **no printable document at all**. The server's
PDF engine registers 16 envelope kinds and none of them was the one document a
homoeopathy hospital has to file — the browser's print button printed a web page, and
there was no artifact to attach, archive or sign.

Measuring that found a second, older defect in the engine itself, and this batch closes
both:

* **A document that has to be filed can be rendered by the server.** ``nch_return_print``
  is a registered kind, ``GET /indicators/nch-return/pdf`` returns it, and the generic
  ``POST /reports/pdf`` route accepts it, so it can also be prepared by a client.
* **A nested list is prose, not a Python repr.** ``_inline`` stopped at the first level,
  so the return's own QCI section — a list of ``{measure, why}`` dicts inside a dict —
  printed ``{'measure': 'Complaints', 'why': 'No register.'}`` on the page. Every level
  is now flattened the same way. This is why the QCI gaps stay nested in the envelope:
  the shape that found the defect is the shape the test holds.
* **A duty the record cannot answer says so.** ``not recorded`` is printed rather than
  a ``-`` that sits in a column of figures and reads as a zero.
* **The QCI section still travels, and stays marked.** A section that is missing looks
  like a section that passed.

WHY THE BEHAVIOUR TESTS BUILD A DATABASE. Whether a duty reaches the document recorded
or not is only observable by running the producer against real rows. The harness is
B130's, unchanged: an in-memory SQLite database, the models created from metadata.
"""

from __future__ import annotations

import asyncio
import io
from datetime import UTC, datetime, timedelta
from pathlib import Path

MONTH_START = datetime(2026, 11, 1, tzinfo=UTC)
MONTH_END = datetime(2026, 12, 1, tzinfo=UTC)

ROOT = Path(__file__).resolve().parents[2]
RETURN_SERVICE = ROOT / "backend" / "app" / "services" / "compliance_return.py"
PDF_SERVICE = ROOT / "backend" / "app" / "services" / "report_pdf.py"
ENDPOINT = ROOT / "backend" / "app" / "api" / "v1" / "endpoints" / "indicators.py"
JS_RETURN = ROOT / "frontend" / "js" / "ui" / "compliance-return.js"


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
    session.add_all(
        [
            _census(_day(1), ventilator=True),
            _census(_day(2), ventilator=True),
            _infection("vap", _day(5)),
        ]
    )
    await session.commit()


def _envelope() -> dict:
    from app.services.compliance_return import nch_return_envelope

    async def build(session):
        return await nch_return_envelope(session, MONTH_START, MONTH_END)

    return _scenario(build, _seed_two_ventilator_days_and_one_vap)()


# ------------------------------------------------------------------ the envelope
def test_the_return_becomes_a_print_envelope_of_its_own_kind() -> None:
    envelope = _envelope()
    assert envelope["report_type"] == "nch_return_print"
    assert envelope["title"].startswith("NCH monthly return")
    assert "2026-11-01" in envelope["title"] and "2026-12-01" in envelope["title"]
    assert envelope["generated_at"] is not None


def test_every_duty_of_the_return_reaches_the_document() -> None:
    from app.services.compliance_return import monthly_return

    async def both(session):
        return (
            await monthly_return(session, MONTH_START, MONTH_END),
            await __import__(
                "app.services.compliance_return", fromlist=["nch_return_envelope"]
            ).nch_return_envelope(session, MONTH_START, MONTH_END),
        )

    document, envelope = _scenario(both, _seed_two_ventilator_days_and_one_vap)()
    assert len(document["duties"]) == 4, "the NCH return declares four duties"
    assert len(envelope["data"]["duties"]) == len(document["duties"]), (
        "a duty went missing on the way out"
    )
    for row, duty in zip(envelope["data"]["duties"], document["duties"], strict=True):
        assert row["duty"] == duty["label"]
        assert row["standard"] == duty["standard"]
        assert row["value"] == duty["value"]
        assert row["unit"] == duty["unit"]


def test_a_duty_the_record_cannot_answer_says_so() -> None:
    from app.services.compliance_return import monthly_return

    async def both(session):
        return (
            await monthly_return(session, MONTH_START, MONTH_END),
            await __import__(
                "app.services.compliance_return", fromlist=["nch_return_envelope"]
            ).nch_return_envelope(session, MONTH_START, MONTH_END),
        )

    document, envelope = _scenario(both, _seed_two_ventilator_days_and_one_vap)()
    statuses = []
    for row, duty in zip(envelope["data"]["duties"], document["duties"], strict=True):
        expected = "recorded" if duty["available"] else "not recorded"
        assert row["status"] == expected
        statuses.append(row["status"])
    assert set(statuses) <= {"recorded", "not recorded"}


def test_the_qci_section_travels_and_stays_marked() -> None:
    envelope = _envelope()
    qci = envelope["data"]["qci"]
    assert qci["supported"] == "no"
    assert qci["note"]
    measures = qci["measures_not_held"]
    assert len(measures) >= 4, "a section that is missing looks like a section that passed"
    for measure in measures:
        assert measure["measure"] and measure["why_it_cannot_be_answered"]
    assert "measures_not_held" in qci, "the gaps stay nested in the section they belong to"


# ------------------------------------------------------------------ the document itself
def test_the_kind_is_registered_with_the_pdf_engine() -> None:
    from app.services.report_pdf import ENVELOPE_KINDS

    assert ENVELOPE_KINDS.get("nch_return_print") == "NCH Monthly Return"


def test_the_filed_pdf_prints_the_return_and_not_a_python_repr() -> None:
    from app.services.report_pdf import render_envelope_pdf
    from pypdf import PdfReader

    envelope = _envelope()
    pdf = render_envelope_pdf(envelope)
    assert pdf[:4] == b"%PDF"
    text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf)).pages)

    assert "NCH monthly return" in text
    assert "NCH Code of Ethics 7(2)" in text, "the standard each duty answers must be printed"
    assert "QCI" in text
    # The defect this batch closes: a nested list used to arrive on the page as a dict.
    assert "'measure'" not in text and "{" not in text, (
        "a nested list printed as a Python repr on a filed document"
    )
    assert "Patient satisfaction" in text, "the QCI gaps must reach the page in words"
    for leaked in ("exposure_name", "None", "'per'"):
        assert leaked not in text, f"the document leaked a programming value: {leaked}"


def test_a_nested_list_is_flattened_at_every_level() -> None:
    """The engine defect, as a test: two levels of nesting, one line of prose."""

    from app.services.report_pdf import _flat_text

    value = {
        "section": "QCI",
        "gaps": [
            {"measure": "Complaints", "why": {"register": "none", "closure": "none"}},
            {"measure": "Safety culture", "why": "No survey instrument."},
        ],
    }
    text = _flat_text(value)
    assert "{" not in text and "[" not in text
    assert "Measure: Complaints" in text
    assert "Register: none" in text
    assert "Measure: Safety culture" in text


def test_the_pdf_is_byte_deterministic_for_the_same_return() -> None:
    from app.services.report_pdf import render_envelope_pdf

    envelope = _envelope()
    pinned = {**envelope, "generated_at": datetime(2026, 12, 1, tzinfo=UTC)}
    assert render_envelope_pdf(pinned) == render_envelope_pdf(pinned)


# ------------------------------------------------------------------ the endpoint
def test_the_pdf_endpoint_is_declared_before_the_code_route() -> None:
    source = ENDPOINT.read_text(encoding="utf-8")
    pdf_at = source.index('"/nch-return/pdf"')
    code_at = source.index('@router.get(\n    "/{code}",')
    assert pdf_at < code_at, "`/nch-return/pdf` would be swallowed by `/{code}`"


def test_the_pdf_endpoint_asks_for_the_export_permission() -> None:
    source = ENDPOINT.read_text(encoding="utf-8")
    block = source[source.index('"/nch-return/pdf"'):]
    block = block[: block.index("@router.get", 10)]
    assert 'require("reporting.export")' in block
    assert "nch_return_envelope(" in block
    assert "render_envelope_pdf(" in block


def test_the_return_can_be_downloaded_as_a_pdf() -> None:
    from tests._qa_harness import auth_headers, make_client

    with make_client() as client:
        response = client.get(
            "/api/v1/indicators/nch-return/pdf?start=2026-11-01&end=2026-12-01",
            headers=auth_headers(),
        )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    assert response.content[:4] == b"%PDF"
    assert "nch-return" in response.headers.get("content-disposition", "")


def test_the_return_pdf_is_not_public() -> None:
    from tests._qa_harness import make_client

    with make_client() as client:
        response = client.get("/api/v1/indicators/nch-return/pdf")
    assert response.status_code in (401, 403), response.status_code


def test_the_engine_accepts_the_kind_through_the_generic_render_route() -> None:
    from tests._qa_harness import auth_headers, make_client

    envelope = {**_envelope(), "generated_at": "2026-12-01T00:00:00+00:00"}
    with make_client() as client:
        types = client.get("/api/v1/reports/pdf/types", headers=auth_headers()).json()
        assert "nch_return_print" in types["report_types"]
        response = client.post(
            "/api/v1/reports/pdf", json={"envelope": envelope}, headers=auth_headers()
        )
    assert response.status_code == 200, response.text
    assert response.content[:4] == b"%PDF"


def test_the_return_screen_offers_the_download_it_now_has() -> None:
    source = JS_RETURN.read_text(encoding="utf-8")
    assert 'id="return-pdf"' in source
    assert "/api/v1/indicators/nch-return/pdf?" in source
    assert "URL.createObjectURL" in source


def test_the_return_service_shapes_the_document_and_computes_nothing() -> None:
    source = RETURN_SERVICE.read_text(encoding="utf-8")
    body = source[source.index("async def nch_return_envelope("):]
    assert "monthly_return(" in body, "the envelope must carry the one return, not a second"
    for forbidden in ("COMPUTERS[", "readiness(", "compute("):
        assert forbidden not in body, f"the envelope recomputed a figure: {forbidden}"


def test_the_pdf_engine_still_renders_every_kind_it_registers() -> None:
    """The new kind must not be the one that breaks the generic path."""

    from app.services.report_pdf import ENVELOPE_KINDS, render_envelope_pdf

    for kind in ENVELOPE_KINDS:
        env = {
            "report_type": kind,
            "generated_at": "2026-12-01",
            "data": {"A": 1},
            "sections": [],
        }
        if kind == "clinical_print":
            env = {**env, "selected_sections": ["A"], "report": {"data": {"A": 1}}}
        assert render_envelope_pdf(env)[:4] == b"%PDF", kind
