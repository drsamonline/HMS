"""Batch 119 — the patient-safety incident register (NABH PSQ.1).

`docs/NABH-MAPPING.md` said, in one cell, "Not implemented" and, in the roadmap
below it, "a register of incidents and near-misses, separate from adverse drug
events, with review and closure". This file is the proof that the cell is now a
description of code rather than of an intention.

What it holds to:

* recording is not reviewing, and reviewing is not closing - each is refused out of
  order, because a register whose "closed" means "waved through" is the thing an
  assessor asks about;
* a near-miss is a severity, not an omission;
* the report counts what is late instead of hoping somebody notices;
* the API boundary answers 422 with the rule named, not a 500.

The pharmacovigilance register is deliberately untouched: an adverse drug event is
an NCH duty under regulation 37 and lives at `/compliance/adverse-events`.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from _qa_harness import api_get, api_post, make_client

from app.core.permissions import CODES
from app.models.incident import INCIDENT_TYPES, SEVERITIES, STATUSES


def _incident(**overrides) -> dict:
    payload = {
        "incident_type": "fall",
        "severity": "moderate",
        "occurred_at": datetime.now(UTC).isoformat(),
        "description": "Found on the floor beside bed 4; no injury, helped up.",
        "location": "IPD ward A",
        "immediate_action": "Vitals checked, doctor informed, bed rail fitted.",
    }
    payload.update(overrides)
    return payload


def _record(client, **overrides) -> dict:
    response = api_post(client, "/incidents", json=_incident(**overrides))
    assert response.status_code == 201, response.text
    return response.json()


# ------------------------------------------------------------------ the catalogue
def test_the_three_codes_are_declared() -> None:
    assert {"incidents.read", "incidents.write", "incidents.review"} <= CODES


def test_the_vocabularies_are_closed() -> None:
    assert "near_miss" in SEVERITIES
    assert "sentinel" in INCIDENT_TYPES
    assert STATUSES == ("open", "under_review", "closed")


# ------------------------------------------------------------------- recording
def test_an_incident_is_recorded_open_and_unreviewed() -> None:
    with make_client() as client:
        body = _record(client)

        assert body["status"] == "open", "recording is not reviewing"
        assert body["reviewed_at"] is None and body["review_notes"] is None
        assert body["closed_at"] is None
        assert body["recorded_by"] > 0


def test_a_near_miss_is_recorded_as_one() -> None:
    """The grade a hospital learns from, and the one an incident form loses."""

    with make_client() as client:
        body = _record(
            client,
            severity="near_miss",
            description="Wrong-patient label printed; caught at the counter, nothing given.",
        )
        assert body["severity"] == "near_miss"
        assert body["status"] == "open"


def test_a_near_miss_needs_no_patient() -> None:
    """A near-miss found in a corridor has no patient to attach, and is still an event."""

    with make_client() as client:
        body = _record(client, patient_id=None, severity="near_miss")
        assert body["patient_id"] is None


@pytest.mark.parametrize(
    ("overrides", "needle"),
    [
        ({"description": "   "}, "description"),
        ({"severity": "catastrophic"}, "Severity"),
        ({"incident_type": "vibes"}, "Incident type"),
        ({"occurred_at": (datetime.now(UTC) + timedelta(days=2)).isoformat()}, "future"),
    ],
)
def test_a_bad_record_is_refused_with_the_rule_named(overrides, needle) -> None:
    with make_client() as client:
        response = api_post(client, "/incidents", json=_incident(**overrides))

        assert response.status_code == 422, response.text
        assert needle in response.text, response.text


def test_an_unknown_patient_is_a_404_not_a_stray_row() -> None:
    with make_client() as client:
        response = api_post(client, "/incidents", json=_incident(patient_id=987654))

        assert response.status_code == 404, response.text


# --------------------------------------------------------------- review, close
def test_an_incident_cannot_be_closed_before_it_is_reviewed() -> None:
    with make_client() as client:
        body = _record(client)
        response = api_post(
            client,
            f"/incidents/{body['id']}/close",
            json={"closure_notes": "Sorted."},
        )

        assert response.status_code == 422, response.text
        assert "reviewed" in response.text

        still = api_get(client, f"/incidents/{body['id']}").json()
        assert still["status"] == "open", "a refused close must change nothing"


def test_a_review_says_what_was_learned() -> None:
    with make_client() as client:
        body = _record(client)

        empty = api_post(client, f"/incidents/{body['id']}/review", json={"review_notes": "  "})
        assert empty.status_code == 422, empty.text
        assert "what was learned" in empty.text

        ok = api_post(
            client,
            f"/incidents/{body['id']}/review",
            json={"review_notes": "Rail not raised; ward round will check rails."},
        )
        assert ok.status_code == 200, ok.text
        reviewed = ok.json()
        assert reviewed["status"] == "under_review"
        assert reviewed["reviewed_by"] > 0
        assert reviewed["reviewed_at"] is not None


def test_a_review_cannot_be_repeated() -> None:
    with make_client() as client:
        body = _record(client)
        first = api_post(client, f"/incidents/{body['id']}/review", json={"review_notes": "A."})
        assert first.status_code == 200, first.text

        second = api_post(client, f"/incidents/{body['id']}/review", json={"review_notes": "B."})
        assert second.status_code == 422, second.text
        assert "already been reviewed" in second.text


def test_a_closed_incident_keeps_who_closed_it_and_why() -> None:
    with make_client() as client:
        body = _record(client)
        api_post(client, f"/incidents/{body['id']}/review", json={"review_notes": "A."})

        closed = api_post(
            client,
            f"/incidents/{body['id']}/close",
            json={"closure_notes": "Bed rails now checked at every shift handover."},
        )

        assert closed.status_code == 200, closed.text
        row = closed.json()
        assert row["status"] == "closed"
        assert row["closed_by"] > 0
        assert row["closed_at"] is not None
        assert row["closure_notes"].startswith("Bed rails now checked")
        assert row["review_notes"] == "A.", "closing does not erase the review"

        again = api_post(
            client, f"/incidents/{body['id']}/close", json={"closure_notes": "Again."}
        )
        assert again.status_code == 422, again.text
        assert "already closed" in again.text


def test_a_closed_incident_cannot_be_reviewed_afterwards() -> None:
    with make_client() as client:
        body = _record(client)
        api_post(client, f"/incidents/{body['id']}/review", json={"review_notes": "A."})
        api_post(client, f"/incidents/{body['id']}/close", json={"closure_notes": "B."})

        late = api_post(client, f"/incidents/{body['id']}/review", json={"review_notes": "C."})
        assert late.status_code == 422, late.text
        assert "closed" in late.text


# ----------------------------------------------------------------- the register
def test_the_register_filters_and_refuses_a_bad_filter() -> None:
    with make_client() as client:
        _record(client, severity="minor")
        _record(client, severity="sentinel", incident_type="sentinel")

        everything = api_get(client, "/incidents").json()
        assert len(everything) == 2

        sentinel = api_get(client, "/incidents?severity=sentinel").json()
        assert len(sentinel) == 1 and sentinel[0]["severity"] == "sentinel"

        open_only = api_get(client, "/incidents?status=open").json()
        assert len(open_only) == 2

        bad = api_get(client, "/incidents?status=archived")
        assert bad.status_code == 422, bad.text


def test_the_report_counts_statuses_severities_and_what_is_late() -> None:
    with make_client() as client:
        fresh = _record(client)
        stale = _record(
            client,
            occurred_at=(datetime.now(UTC) - timedelta(days=30)).isoformat(),
        )
        reviewed = _record(client)
        api_post(client, f"/incidents/{reviewed['id']}/review", json={"review_notes": "A."})
        api_post(client, f"/incidents/{reviewed['id']}/close", json={"closure_notes": "B."})

        report = api_get(client, "/incidents/register").json()

        assert report["total"] == 3
        assert report["by_status"] == {"open": 2, "under_review": 0, "closed": 1}
        assert report["by_severity"]["moderate"] == 3
        assert report["by_type"]["fall"] == 3
        assert report["overdue_review"] == 1, (
            "only the incident that has sat open for 30 days is late - "
            f"{fresh['id']} and {stale['id']} must not both count"
        )
        assert report["review_due_days"] == 7
        assert "PSQ.1" in report["requirement"]


def test_the_register_is_not_the_pharmacovigilance_register() -> None:
    """Two registers, two duties: recording an incident must not appear as an ADE."""

    with make_client() as client:
        _record(client, severity="major")

        adverse = api_get(client, "/compliance/adverse-events").json()
        assert adverse == []

        register = api_get(client, "/incidents/register").json()
        assert register["total"] == 1


def test_an_unknown_incident_is_a_404() -> None:
    with make_client() as client:
        assert api_get(client, "/incidents/424242").status_code == 404
        reviewed = api_post(client, "/incidents/424242/review", json={"review_notes": "A."})
        assert reviewed.status_code == 404, reviewed.text


def test_the_register_needs_a_login() -> None:
    with make_client() as client:
        assert client.get("/api/v1/incidents").status_code == 401
        assert client.post("/api/v1/incidents", json=_incident()).status_code == 401
