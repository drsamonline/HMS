"""
The monthly return a homoeopathy hospital has to be able to produce.

The NCH Code of Ethics makes four things software-visible, and this gathers them
into one document for a period: who prescribed and under what registration, how often
a change of treatment was justified, what certificates were issued, and what adverse
events were reported.

It is deliberately a document rather than four numbers. A return is something a
hospital files, and filing four separate figures from four screens is how one of them
ends up from the wrong month.

QCI asks a different set of questions - patient experience, complaints, safety
culture - and HHMS holds almost none of that data. Rather than leave the section out,
it is present and marked, so nobody mistakes its absence for a clean result.

Project : Hospital Homoeopathic Management System (HHMS)
Author  : Dr. Sohil Momin
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.indicators import BY_CODE
from app.services import indicators, nch_compliance

#: The NCH duties that make up the return, with the indicator that measures each.
NCH_RETURN = (
    (
        "registration_number",
        "Prescribers with an NCH registration number",
        "NCH Code of Ethics 7(2)",
        None,
    ),
    (
        "reason_recorded",
        "Changes of treatment with a stated reason",
        "NCH Code of Ethics 31(1)",
        "reason_recorded",
    ),
    (
        "certificates_issued",
        "Medical certificates issued and retained",
        "NCH Code of Ethics 7(1)",
        "certificates_issued",
    ),
    (
        "adverse_events_reported",
        "Adverse events reported to an authority",
        "NCH Code of Ethics 37",
        "adverse_events_reported",
    ),
)

#: What QCI asks that HHMS cannot answer yet, and why. Present rather than omitted.
QCI_GAPS = (
    (
        "patient_satisfaction",
        "Patient satisfaction",
        "No feedback register. Nothing in the record asks a patient how the visit was.",
    ),
    (
        "complaints",
        "Complaints received and resolved",
        "No complaints register, and no closure state to measure resolution against.",
    ),
    (
        "safety_culture",
        "Safety culture survey",
        "No survey instrument. This is a staff questionnaire, not a system record.",
    ),
    (
        "access_waiting",
        "Waiting time to consultation",
        "Visit records a start but not a queue entry, so the wait cannot be measured.",
    ),
)


async def monthly_return(
    db: AsyncSession, start: datetime, end: datetime
) -> dict:
    """One period's NCH return, with the QCI section marked."""

    readiness = await nch_compliance.readiness(db)
    registration = readiness["prescriber_registration"]

    duties = []
    for code, label, standard, indicator_code in NCH_RETURN:
        if code == "registration_number":
            # A count of practitioners, not a ratio: the readiness report already
            # knows who is missing one.
            duties.append(
                {
                    "code": code,
                    "label": label,
                    "standard": standard,
                    "value": registration["missing_count"],
                    "unit": "practitioners without a number",
                    "available": True,
                    "source": "GET /api/v1/compliance/nch-readiness",
                }
            )
            continue

        indicator = BY_CODE[indicator_code]
        # `compute()` rather than `COMPUTERS[...]`: for a rate it reads the quotient
        # and the two halves it divides in ONE pass, so the return cannot carry a
        # number beside a denominator from a different moment. `COMPUTERS[...]` gives
        # the value alone, which is how the filed return came to show a bare `0.0`.
        report = await indicators.compute(db, indicator_code, start, end)
        duty = {
            "code": code,
            "label": label,
            "standard": standard,
            "value": report["value"],
            "unit": indicator.unit,
            "available": report["available"],
            "source": f"indicator {indicator_code}",
        }
        if report.get("parts") is not None:
            # The exposure travels with the rate into the document the hospital files.
            duty["parts"] = report["parts"]
        duties.append(duty)

    return {
        "period": {"start": start.date().isoformat(), "end": end.date().isoformat()},
        "title": "NCH monthly return",
        "duties": duties,
        "qci": {
            "supported": False,
            "note": (
                "QCI measures patient experience and safety culture, which this "
                "system does not record. The gaps are listed rather than omitted."
            ),
            "gaps": [
                {"code": code, "name": name, "reason": reason}
                for code, name, reason in QCI_GAPS
            ],
        },
    }


async def nch_return_envelope(
    db: AsyncSession, start: datetime, end: datetime
) -> dict:
    """The NCH return as a print envelope, so the document can be filed as a PDF.

    ``monthly_return()`` returns the figures; the server's PDF engine renders print
    envelopes and had no kind for this document, so the one thing a hospital has to
    *file* was the one thing it could not print. The payload is the same return,
    re-shaped for the renderer and nothing else:

    * a duty the record cannot answer says ``not recorded`` instead of printing ``-``
      beside a figure that looks like a zero;
    * the QCI section travels with it and stays marked, so a section that cannot be
      answered is never mistaken for one that passed.

    The QCI gaps stay a nested list inside the section they belong to, which is the
    shape that found the renderer defect B131 also closes: a list nested inside a dict
    used to print as a Python ``dict`` repr on the page.
    """

    document = await monthly_return(db, start, end)

    duties = []
    for duty in document["duties"]:
        row = {
            "duty": duty["label"],
            "standard": duty["standard"],
            "value": duty["value"],
            "unit": duty["unit"],
            "status": "recorded" if duty["available"] else "not recorded",
        }
        duties.append(row)

    return {
        "report_type": "nch_return_print",
        "title": f"NCH monthly return — {document['period']['start']} to {document['period']['end']}",
        "generated_at": datetime.now(UTC),
        "data": {
            "period": document["period"],
            "duties": duties,
            "qci": {
                "supported": "no",
                "note": document["qci"]["note"],
                "measures_not_held": [
                    {"measure": gap["name"], "why_it_cannot_be_answered": gap["reason"]}
                    for gap in document["qci"]["gaps"]
                ],
            },
        },
    }


__all__ = ["NCH_RETURN", "QCI_GAPS", "monthly_return", "nch_return_envelope"]
