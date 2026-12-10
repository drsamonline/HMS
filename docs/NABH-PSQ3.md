# NABH PSQ.3 — what HHMS can measure, and what it cannot

PSQ.3 is the chapter that asks a hospital to measure itself: 32 mandatory
organisational indicators and 18 department-specific ones, reported monthly. It is
the largest gap between this product and an assessment.

This document does not list 32 indicator names. **The authoritative list lives in the
NABH standard document, which is not in this repository**, and a list written from
memory would be one a hospital could not rely on. What follows is the honest
structure: the families those indicators fall into, the data each needs, whether HHMS
records it today, and — where it does — the indicator that already serves it.

The machine-readable version of this is `backend/app/core/psq3.py`, served at
`GET /api/v1/indicators/psq3`, so the product reports its own coverage rather than
leaving a hospital to discover it.

---

## Summary

| | Count |
|---|---|
| Families PSQ.3 covers | 11 |
| Families with **any** data in HHMS | 6 |
| Families **fully** reportable today | 3 |
| Live indicators serving them | 12 |

## The families

| Family | Indicators usually reported | HHMS holds the data? | What is missing |
|---|---|---|---|
| Access and outpatient activity | OPD footfall, new to follow-up, referral rate | **yes** | — |
| Clinical process | Prescriptions per visit, investigations reported | **yes** | — |
| Records and consent | Consent completeness, record completeness, certificate turnaround | partial | A consent register. Certificate issuance is recorded; the consent that should precede a procedure is not |
| Inpatient activity | Admissions, bed occupancy, average length of stay | **yes** | — |
| Medication safety | Medication errors, adverse drug events, look-alike sound-alike | partial | An incident register. The pharmacovigilance table records adverse events to products, which is **one indicator in this family, not the family** |
| Patient safety incidents | Falls, pressure ulcers, sentinel events, wrong-patient events | **no** | A general incident register with severity, review and closure. The denominator a rate divides by is no longer missing: `patient_days` counts inpatient bed-days |
| Healthcare-associated infection | SSI, VAP, CAUTI, bloodstream infection, hand hygiene | partial | SSI, which divides by procedures HHMS does not record. **VAP, CAUTI, bloodstream infection and hand hygiene compliance are reportable**: `InfectionEvent` is the surveillance register (site, organism, onset date) that supplies the numerator, `ventilator_days`, `catheter_days` and `central_line_days` count the device-day denominators from the `DeviceDay` daily census, and `HandHygieneObservation` counts the opportunities and compliant moments an audit session watched |
| Clinical outcomes | Mortality, unplanned re-admission, return to theatre, DAMA | partial | Mortality and DAMA are computable since `Discharge.discharge_outcome` was added; **return to theatre** still needs a theatre list |
| Patient experience | Satisfaction, complaints received and resolved | **no** | A feedback and complaints register |
| Staff safety | Needle-stick and sharps injuries, staff injury reporting | **no** | A staff incident register, separate from patient incidents |
| Theatre utilisation | Theatre utilisation, cancelled procedures | **no** | A theatre list with planned and actual times |

## A correction, and what it taught

The first version of this document said length of stay could not be computed because
there was no discharge timestamp anywhere. **That was wrong.** `Admission` has no
discharge timestamp, but a separate `Discharge` table does — with
`discharge_datetime`, written by the discharge service. The data was there; the
assessment had looked in one place.

Length of stay and thirty-day re-admission are now computed from that join, with no
schema change at all.

What genuinely was missing is the **outcome**. `Discharge.discharge_status` answers
whether the record is valid (`discharged` or `cancelled`), not what happened to the
patient. Mortality and discharge against medical advice therefore had no denominator
that meant anything.

`Discharge.discharge_outcome` now records `routine`, `expired`, `against_advice` or
`transferred`. It is nullable and existing rows are left null: an episode nobody
classified has an unknown outcome, not a good one, and the mortality denominator
counts only episodes with a recorded outcome — so mortality cannot fall simply
because record-keeping got worse.

The lesson is recorded rather than tidied away: a gap analysis that names one table
and not its siblings will report a gap that is not there.

## The denominator: bed-days, and why it was the thing to build first

A falls rate is not a count. It is falls per 1,000 patient-days, and a hospital that
cannot count patient-days cannot report the rate at all — it can only report how many
falls happened, which is a number that falls when the ward is empty.

`patient_days` (`backend/app/services/indicators.py`, declared in the spine) counts
the bed-days each inpatient episode occupies **inside the period being reported**:

* A stay that began before the period contributes only the part inside it, so
  February and March cannot both claim the whole stay and halve every rate.
* A stay that has not been discharged runs to the end of the period. Without that
  rule the current month would report zero patient-days until it closed, and every
  rate in it would be undefined exactly when someone wants to look at it.
* A discharge whose status is `cancelled` does not end the episode; the patient did
  not leave when that row says.
* An admission cancelled before it started is not a bed-day at all.
* An empty month is `0.0` and a rate over it is `None`. An inverted period is
  `None`: there is no window to measure, which is a different statement.

What this does **not** unlock is a single PSQ.3 indicator. The registers are still
missing — there is nothing to put in the numerator. What it removes is the excuse
that the denominators were the hard part: for falls and pressure ulcers they were
arithmetic on records the hospital already keeps.

## Device-days: the second denominator (B120)

Device-days are a **daily census**, not an event table, and that is what was missing:
a row per inpatient per day saying which devices that patient was on. `DeviceDay` is
that row, and three indicators read it — `ventilator_days`, `catheter_days` and
`central_line_days` — which are the denominators a VAP, CAUTI and bloodstream-infection
rate divide by. A census row with all three flags false is a real and useful fact: the
patient was on nothing, and the ward can prove it counted.

The rule the census holds to is this document's own "the zero that is not a zero",
now enforced in code:

* **No census rows in the period is `None`.** A ward where nobody was ventilated and a
  ward where nobody counted both print zero if you let them, and only one is a fact.
* **Rows that all say "no device" is `0.0`.** The census was kept; that zero is
  measurable and a rate over it means something.

The **surveillance register** — the numerator — arrived at B121: `InfectionEvent`
records one row per diagnosed infection, with its site (`vap`, `cauti`, `bsi`), the
organism grown and the onset date, and `vap_rate`, `cauti_rate` and `bsi_rate` divide
those cases by the matching device-days per 1,000.

The **hand hygiene audit** arrived at B122: `HandHygieneObservation` records one row per
observation session — ward, shift, day, the opportunities the observer counted and how
many of those were taken — and `hand_hygiene_compliance` reports the percentage. It is a
session, not a per-moment log, because that is how the audit is done on paper and a
per-moment table would invite an app to invent moments nobody watched. No audit at all
is `None`, zero opportunities is `None` (0/0 has no percentage), and ten moments watched
with none performed is a real `0.0` that a dashboard must not suppress.

One of the five indicators is still out of reach and the family still reports
`data_held: false` for it: a surgical site infection divides by procedures, which HHMS
does not record.

The rate has a third state the spine's rule does not cover. **Zero device-days is
`None`, not `0.0`**: nobody on the device means no exposure to divide by, and printing
zero would read as a perfect ward rather than an empty one. A case recorded against zero
exposure is a data problem for a person to resolve, never a rate for a dashboard. And
because a register that was never opened reads as zero cases, the case count and the
exposure are reported separately — only the denominator can say whether a zero means
anything.

## The zero that is not a zero

An infection family with no surveillance register reports **nothing**, not zero. A
hospital with no ventilators has no VAP rate; a hospital that never counted also has
no VAP rate, and the two must not look the same on a report. Every family above with
`data_held: false` is reported as unavailable, with the reason, rather than as a zero.

This is the same rule the indicator spine follows: a ratio with an empty denominator
is `None`, never `0`.

## What would move each family

Ordered by cost, cheapest first.

1. ~~**Discharge timestamp**~~ — done. The timestamp already existed on `Discharge`;
   what was added is the outcome, which unlocked mortality and DAMA. Length of stay
   and re-admission came free once the right table was read.
2. **Incident register** — one table with patient or staff, category, severity,
   review and closure. Unlocks three families: patient safety, staff safety and the
   rest of medication safety.
3. **Consent register** — one table linked to procedure. Unlocks records and consent.
4. **Feedback and complaints register** — one table. Unlocks patient experience.
5. ~~**Infection surveillance**~~ — done. The **device-day census** it needed is in
   (`DeviceDay` → `ventilator_days`, `catheter_days`, `central_line_days`), patient days
   are counted (`patient_days`), the register (`InfectionEvent`) supplies who was
   infected, with what and when, and the hand hygiene audit
   (`HandHygieneObservation`) supplies the compliance rate. Four of the five indicators
   report; only SSI is left, and it needs a procedure list this product does not keep.
6. **Theatre list** — planned against actual times. Unlocks utilisation.

## What this means for a sales conversation

A hospital can be told, today and without exaggeration: HHMS produces ten indicators
across three complete PSQ.3 families, counts the bed-days every safety rate divides
by, and tells you honestly which of the remaining eight it cannot yet support and
why. That is a better position than a dashboard of
32 numbers whose definitions nobody can check.
