"""
The indicator catalogue.

Every number a hospital reports is defined once, here, in words a clinician can
argue with: what is counted, what it is divided by, over what period, and which NABH
element it answers. The engine computes what this declares; nothing computes a
figure that is not declared.

The alternative - a dashboard query per number - is how two screens end up showing
two different occupancies for the same day, and how a hospital discovers the
disagreement in front of an assessor.

Rules this catalogue holds to:

* Every indicator names its numerator and denominator in prose. A ratio whose
  denominator is not stated is a number nobody can check.
* An indicator with no data returns ``None``, never zero. "No admissions this month"
  and "0% of admissions were discharged" are different statements, and only one of
  them is true.
* Nothing here is invented for the dashboard. If the record does not hold the data,
  the indicator is not in the catalogue - it belongs on the roadmap instead.

Project : Hospital Homoeopathic Management System (HHMS)
Author  : Dr. Sohil Momin
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Indicator:
    """One reportable number."""

    code: str
    name: str
    #: What is counted.
    numerator: str
    #: What it is divided by, or "count" for a plain number.
    denominator: str
    #: What the value means: a count, a percentage, a duration in days.
    unit: str
    #: The NABH element or NCH regulation this answers, where one applies.
    standard: str | None
    #: Which group of the dashboard it belongs to.
    group: str


INDICATORS: tuple[Indicator, ...] = (
    Indicator(
        code="opd_footfall",
        name="OPD footfall",
        numerator="Outpatient visits that started in the period",
        denominator="count",
        unit="visits",
        standard="NABH AAC.5",
        group="activity",
    ),
    Indicator(
        code="new_vs_followup",
        name="New to follow-up ratio",
        numerator="New visits in the period",
        denominator="Follow-up visits in the period",
        unit="ratio",
        standard="NABH AAC.5",
        group="activity",
    ),
    Indicator(
        code="bed_occupancy",
        name="Bed occupancy",
        numerator="Beds occupied at the end of the period",
        denominator="Active beds",
        unit="percent",
        standard="NABH COP.3",
        group="inpatient",
    ),
    Indicator(
        code="inpatients_admitted",
        name="Inpatients admitted",
        numerator="Admissions that started in the period",
        denominator="count",
        unit="admissions",
        standard="NABH COP.1",
        group="inpatient",
    ),
    Indicator(
        code="patient_days",
        name="Inpatient bed-days",
        numerator=(
            "Days each inpatient episode occupied a bed inside the period, counting "
            "the part of an episode that falls inside it and treating an episode that "
            "has not ended as still occupying its bed"
        ),
        denominator="count",
        unit="days",
        standard="NABH PSQ.3",
        group="inpatient",
    ),
    Indicator(
        code="ventilator_days",
        name="Ventilator days",
        numerator=(
            "Census days on which an inpatient was recorded as being on a ventilator "
            "inside the period, one day per patient per day"
        ),
        denominator="count",
        unit="days",
        standard="NABH PSQ.3",
        group="inpatient",
    ),
    Indicator(
        code="catheter_days",
        name="Urinary catheter days",
        numerator=(
            "Census days on which an inpatient was recorded as having a urinary "
            "catheter inside the period, one day per patient per day"
        ),
        denominator="count",
        unit="days",
        standard="NABH PSQ.3",
        group="inpatient",
    ),
    Indicator(
        code="central_line_days",
        name="Central line days",
        numerator=(
            "Census days on which an inpatient was recorded as having a central line "
            "inside the period, one day per patient per day"
        ),
        denominator="count",
        unit="days",
        standard="NABH PSQ.3",
        group="inpatient",
    ),
    Indicator(
        code="vap_rate",
        name="Ventilator-associated pneumonia",
        numerator=(
            "Infections registered at site `vap` with an onset date inside the period"
        ),
        denominator="Ventilator-days in the same period, per 1,000",
        unit="per_1000_device_days",
        standard="NABH PSQ.3",
        group="safety",
    ),
    Indicator(
        code="cauti_rate",
        name="Catheter-associated urinary infection",
        numerator=(
            "Infections registered at site `cauti` with an onset date inside the period"
        ),
        denominator="Urinary catheter-days in the same period, per 1,000",
        unit="per_1000_device_days",
        standard="NABH PSQ.3",
        group="safety",
    ),
    Indicator(
        code="bsi_rate",
        name="Central line-associated bloodstream infection",
        numerator=(
            "Infections registered at site `bsi` with an onset date inside the period"
        ),
        denominator="Central line-days in the same period, per 1,000",
        unit="per_1000_device_days",
        standard="NABH PSQ.3",
        group="safety",
    ),
    Indicator(
        code="ssi_rate",
        name="Surgical site infection",
        numerator=(
            "Infections registered at site `ssi` with an onset date inside the period"
        ),
        denominator="Procedures performed in the same period, per 100",
        unit="per_100_procedures",
        standard="NABH PSQ.3",
        group="safety",
    ),
    Indicator(
        code="hand_hygiene_compliance",
        name="Hand hygiene compliance",
        numerator=(
            "Moments in the period at which hand hygiene was performed, as counted by "
            "a hand hygiene audit session"
        ),
        denominator="Moments at which it was indicated and observed, as a percentage",
        unit="percent",
        standard="NABH PSQ.3",
        group="safety",
    ),
    Indicator(
        code="patient_falls",
        name="Patient falls",
        numerator=(
            "Incidents registered in category `fall` against a patient, with the "
            "incident date inside the period"
        ),
        denominator="Inpatient bed-days in the same period, per 1,000",
        unit="per_1000_patient_days",
        standard="NABH PSQ.3",
        group="safety",
    ),
    Indicator(
        code="pressure_ulcers",
        name="Pressure ulcers",
        numerator=(
            "Incidents registered in category `pressure_ulcer` against a patient, with "
            "the incident date inside the period"
        ),
        denominator="Inpatient bed-days in the same period, per 1,000",
        unit="per_1000_patient_days",
        standard="NABH PSQ.3",
        group="safety",
    ),
    Indicator(
        code="medication_errors",
        name="Medication errors",
        numerator=(
            "Incidents registered in category `medication_error` against a patient, "
            "with the incident date inside the period"
        ),
        denominator="Inpatient bed-days in the same period, per 1,000",
        unit="per_1000_patient_days",
        standard="NABH PSQ.3",
        group="safety",
    ),
    Indicator(
        code="sentinel_events",
        name="Sentinel events",
        numerator=(
            "Incidents registered at severity `sentinel`, whoever they happened to, "
            "with the incident date inside the period"
        ),
        denominator="count",
        unit="incidents",
        standard="NABH PSQ.3",
        group="safety",
    ),
    Indicator(
        code="wrong_patient_events",
        name="Wrong-patient events",
        numerator=(
            "Incidents registered in category `wrong_patient`, with the incident date "
            "inside the period"
        ),
        denominator="count",
        unit="incidents",
        standard="NABH PSQ.3",
        group="safety",
    ),
    Indicator(
        code="look_alike_sound_alike",
        name="Look-alike sound-alike incidents",
        numerator=(
            "Incidents registered in category `look_alike_sound_alike`, with the "
            "incident date inside the period"
        ),
        denominator="count",
        unit="incidents",
        standard="NABH PSQ.3",
        group="safety",
    ),
    Indicator(
        code="needle_stick_injuries",
        name="Needle-stick and sharps injuries",
        numerator=(
            "Incidents registered in category `needle_stick` against a staff member, "
            "with the incident date inside the period"
        ),
        denominator="count",
        unit="incidents",
        standard="NABH PSQ.3",
        group="safety",
    ),
    Indicator(
        code="staff_injury_reports",
        name="Staff injury reports",
        numerator=(
            "Incidents registered against a staff member, in any category, with the "
            "incident date inside the period"
        ),
        denominator="count",
        unit="incidents",
        standard="NABH PSQ.3",
        group="safety",
    ),
    Indicator(
        code="consent_coverage_inpatient",
        name="Consent on file for discharged inpatient episodes",
        numerator=(
            "Inpatient episodes discharged in the period that carry at least one "
            "consent row against the admission, whatever its status"
        ),
        denominator=(
            "Inpatient episodes discharged in the period, as a percentage - every "
            "episode is assumed to need a consent, so a low figure is a prompt to "
            "check the record, not a verdict on the care"
        ),
        unit="percent",
        standard="NABH PSQ.3",
        group="records",
    ),
    Indicator(
        code="consents_recorded",
        name="Consents recorded",
        numerator="Consent rows recorded in the period, in any status",
        denominator="count",
        unit="consents",
        standard="NABH PSQ.3",
        group="records",
    ),
    Indicator(
        code="consent_refusals",
        name="Consents refused or withdrawn",
        numerator=(
            "Consent rows recorded in the period whose status is `refused` or "
            "`withdrawn`"
        ),
        denominator="count",
        unit="consents",
        standard="NABH PSQ.3",
        group="records",
    ),
    Indicator(
        code="patient_satisfaction",
        name="Patient satisfaction",
        numerator=(
            "The mean rating, one to five, of the feedback rows received in the "
            "period that carried a rating"
        ),
        denominator=(
            "the rows that carried one, as an average - not the rows received, "
            "because most complaints arrive unrated and averaging them as zero would "
            "report a satisfaction nobody gave"
        ),
        unit="score",
        standard="NABH PSQ.3",
        group="experience",
    ),
    Indicator(
        code="complaints_received",
        name="Complaints received",
        numerator=(
            "Feedback rows of type `complaint` received in the period, in any status"
        ),
        denominator="count",
        unit="complaints",
        standard="NABH PSQ.3",
        group="experience",
    ),
    Indicator(
        code="complaints_resolved",
        name="Complaints resolved",
        numerator=(
            "Feedback rows of type `complaint` whose resolution date falls inside the "
            "period, whenever they were received"
        ),
        denominator="count",
        unit="complaints",
        standard="NABH PSQ.3",
        group="experience",
    ),
    Indicator(
        code="complaint_resolution_rate",
        name="Complaints resolved against complaints received",
        numerator="Complaints resolved in the period, as `complaints_resolved` counts them",
        denominator=(
            "Complaints received in the period, as `complaints_received` counts them, "
            "as a percentage - the two halves are counted over different events, so a "
            "month that clears a backlog can read above 100, and both counts are "
            "reported beside it for exactly that reason"
        ),
        unit="percent",
        standard="NABH PSQ.3",
        group="experience",
    ),
    Indicator(
        code="prescriptions_per_visit",
        name="Prescriptions per visit",
        numerator="Prescriptions issued in the period",
        denominator="Outpatient visits in the period",
        unit="ratio",
        standard="NABH MOM.4",
        group="clinical",
    ),
    Indicator(
        code="adverse_events_reported",
        name="Adverse events reported",
        numerator="Adverse events marked as reported to an authority",
        denominator="Adverse events recorded in the period",
        unit="percent",
        standard="NCH Code of Ethics 37",
        group="safety",
    ),
    Indicator(
        code="certificates_issued",
        name="Certificates issued",
        numerator="Medical certificates issued in the period",
        denominator="count",
        unit="certificates",
        standard="NCH Code of Ethics 7(1)",
        group="records",
    ),
    Indicator(
        code="reason_recorded",
        name="Changes of treatment with a stated reason",
        numerator="Follow-ups that changed the treatment and stated why",
        denominator="Follow-ups that changed the treatment",
        unit="percent",
        standard="NCH Code of Ethics 31(1)",
        group="clinical",
    ),
    Indicator(
        code="average_length_of_stay",
        name="Average length of stay",
        numerator="Days between admission and discharge for episodes discharged in the period",
        denominator="Episodes discharged in the period",
        unit="days",
        standard="NABH COP.3",
        group="inpatient",
    ),
    Indicator(
        code="readmissions_30d",
        name="Unplanned re-admission within 30 days",
        numerator="Admissions to the same patient within 30 days of a discharge",
        denominator="Episodes discharged in the period",
        unit="percent",
        standard="NABH COP.2",
        group="outcomes",
    ),
    Indicator(
        code="inpatient_mortality",
        name="Inpatient mortality",
        numerator="Episodes that ended with the patient's death",
        denominator="Episodes discharged in the period with a recorded outcome",
        unit="percent",
        standard="NABH COP.2",
        group="outcomes",
    ),
    Indicator(
        code="discharge_against_advice",
        name="Discharge against medical advice",
        numerator="Episodes that ended against medical advice",
        denominator="Episodes discharged in the period with a recorded outcome",
        unit="percent",
        standard="NABH COP.2",
        group="outcomes",
    ),
    Indicator(
        code="investigations_completed",
        name="Investigations with a reported result",
        numerator="Investigations in the period that carry a result",
        denominator="Investigations requested in the period",
        unit="percent",
        standard="NABH COP.6",
        group="clinical",
    ),
    Indicator(
        code="theatre_cases",
        name="Procedures performed",
        numerator="Cases on the theatre list that actually ran in the period",
        denominator="count",
        unit="procedures",
        standard="NABH COP.13",
        group="theatre",
    ),
    Indicator(
        code="theatre_utilisation",
        name="Theatre utilisation",
        numerator="Minutes a booked case actually ran, for the cases booked into the period",
        denominator="Minutes those cases were booked for",
        unit="percent",
        standard="NABH COP.13",
        group="theatre",
    ),
    Indicator(
        code="theatre_cancellations",
        name="Procedures cancelled",
        numerator="Booked cases cancelled in the period",
        denominator="count",
        unit="cases",
        standard="NABH COP.13",
        group="theatre",
    ),
    Indicator(
        code="theatre_cancellation_rate",
        name="Cancellation rate",
        numerator="Booked cases cancelled in the period",
        denominator="Cases booked into the period that were performed or cancelled",
        unit="percent",
        standard="NABH COP.13",
        group="theatre",
    ),
    Indicator(
        code="return_to_theatre",
        name="Return to theatre",
        numerator=(
            "Procedures in the period that followed an earlier procedure on the same "
            "admission within 30 days"
        ),
        denominator="count",
        unit="cases",
        standard="NABH COP.13",
        group="outcomes",
    ),
    Indicator(
        code="return_to_theatre_rate",
        name="Return to theatre rate",
        numerator=(
            "Procedures in the period that followed an earlier procedure on the same "
            "admission within 30 days"
        ),
        denominator="Procedures performed in the period",
        unit="percent",
        standard="NABH COP.13",
        group="outcomes",
    ),
)

BY_CODE: dict[str, Indicator] = {indicator.code: indicator for indicator in INDICATORS}

#: The order the dashboard shows them in.
GROUPS: tuple[tuple[str, str], ...] = (
    ("activity", "Activity"),
    ("clinical", "Clinical quality"),
    ("inpatient", "Inpatient"),
    ("outcomes", "Outcomes"),
    ("safety", "Safety and reporting"),
    ("records", "Records"),
    # B125: the feedback register is the first indicator in this group - it was
    # declared by PSQ.3 from the start, with nothing behind it until now.
    ("experience", "Patient experience"),
    # B126: the theatre list is the last item docs/NABH-PSQ3.md ranked, and the one
    # that unlocks utilisation, cancellations and return to theatre at once.
    ("theatre", "Theatre"),
)

__all__ = ["BY_CODE", "GROUPS", "INDICATORS", "Indicator"]
