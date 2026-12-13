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
| Families with **any** data in HHMS | 11 |
| Families **fully** reportable today | 9 |
| Live indicators serving them | 38 |

These four counts are what `backend/app/core/psq3.py` computes, not a claim made here.
Until B126 this table had drifted from it — it still said nine families with data, six
complete and twenty-seven indicators two batches after the code had moved on. A summary
that is typed by hand is a summary that goes stale, so the numbers now come from
`GET /api/v1/indicators/psq3`.

## The families

| Family | Indicators usually reported | HHMS holds the data? | What is missing |
|---|---|---|---|
| Access and outpatient activity | OPD footfall, new to follow-up, referral rate | **yes** | — |
| Clinical process | Prescriptions per visit, investigations reported | **yes** | — |
| Records and consent | Consent completeness, record completeness, certificate turnaround | partial | Medical record completeness and certificate turnaround. The consent register is in (`Consent`, B124): consent on file per discharged episode, and refusals and withdrawals are counted. Consent completeness in the NABH sense divides by procedures, and HHMS keeps no procedure master |
| Inpatient activity | Admissions, bed occupancy, average length of stay | **yes** | — |
| Medication safety | Medication errors, adverse drug events, look-alike sound-alike | **yes** | — |
| Patient safety incidents | Falls, pressure ulcers, sentinel events, wrong-patient events | **yes** | — |
| Healthcare-associated infection | SSI, VAP, CAUTI, bloodstream infection, hand hygiene | **yes** | — All five report. `InfectionEvent` is the surveillance register (site, organism, onset date) and its site vocabulary is a database constraint: `vap`, `cauti`, `bsi` and, since B127, `ssi`. `ventilator_days`, `catheter_days` and `central_line_days` count the device-day denominators, `theatre_cases` counts the procedures a surgical site infection divides by, and `HandHygieneObservation` counts the opportunities and compliant moments an audit watched |
| Clinical outcomes | Mortality, unplanned re-admission, return to theatre, DAMA | **yes** | — Mortality and DAMA are computable since `Discharge.discharge_outcome` was added, and **return to theatre** arrived with the theatre list (`TheatreCase`, B126): `return_to_theatre` counts a second operation on the same admission inside thirty days, and `return_to_theatre_rate` divides it by the procedures performed |
| Patient experience | Satisfaction, complaints received and resolved | **yes** | — `Feedback` is the register (B125): a complaint, compliment or suggestion, how it arrived, the category a complaint carries, the rating where one was given, and whether and when it was resolved. Satisfaction is the mean of the ratings given and the count it averaged, so an unrated complaint is not a zero |
| Staff safety | Needle-stick and sharps injuries, staff injury reporting | **yes** | — |
| Theatre utilisation | Theatre utilisation, cancelled procedures | partial | The theatre's **opening hours**. The list is in (`TheatreCase`, B126) with planned and actual times, so `theatre_utilisation`, `theatre_cancellations` and `theatre_cancellation_rate` report — but utilisation is the share of **booked** minutes used, not of available theatre time, because this product keeps no theatre session calendar |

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
records one row per diagnosed infection, with its site (`vap`, `cauti`, `bsi`, and
`ssi` since B127), the organism grown and the onset date, and `vap_rate`, `cauti_rate`
and `bsi_rate` divide those cases by the matching device-days per 1,000.

The **hand hygiene audit** arrived at B122: `HandHygieneObservation` records one row per
observation session — ward, shift, day, the opportunities the observer counted and how
many of those were taken — and `hand_hygiene_compliance` reports the percentage. It is a
session, not a per-moment log, because that is how the audit is done on paper and a
per-moment table would invite an app to invent moments nobody watched. No audit at all
is `None`, zero opportunities is `None` (0/0 has no percentage), and ten moments watched
with none performed is a real `0.0` that a dashboard must not suppress.

The fifth indicator closed at B127. A surgical site infection divides by **procedures**,
not by a device, so it is the one site deliberately absent from the device-rate table:
`ssi_rate` reads the register's `ssi` cases and divides them by `theatre_cases` (B126),
per 100 operations rather than per 1,000 device-days. The family therefore reports
`data_held: true` and names no gap at all.

The rate has a third state the spine's rule does not cover. **Zero device-days is
`None`, not `0.0`**: nobody on the device means no exposure to divide by, and printing
zero would read as a perfect ward rather than an empty one. A case recorded against zero
exposure is a data problem for a person to resolve, never a rate for a dashboard. And
because a register that was never opened reads as zero cases, the case count and the
exposure are reported separately — only the denominator can say whether a zero means
anything.

## The incident register: one table, three families (B123)

Three PSQ.3 families were waiting on the same thing, and it was not three things. The
roadmap below ranked "one table with patient or staff, category, severity, review and
closure" second, cheapest-first, because **patient safety**, the rest of **medication
safety** and **staff safety** all ask the same question about the same kind of record.

`Incident` is that table: one row per recorded incident, with the day it happened, the
day it was reported, who it happened to (`patient`, `staff`, `visitor`), the category,
the severity, and where the review has got to (`open`, `under_review`, `closed` plus the
day it closed).

Five rules are constraints in the database, not conventions in a service:

* **A category that is not an opinion is pinned to its person kind.** A fall is a
  patient incident and a needle-stick is a staff injury; the register refuses the other
  rather than storing it. `other` is the honest catch-all, and it pins nobody.
* **A staff incident carries no admission**, so a staff injury is never divided by
  patient bed-days.
* **A report cannot precede the incident it reports.** Same-day is normal; a report
  stamped earlier is a clock or a typo, and either way it is not a duration anybody can
  report.
* **Closed means closed on a date, and a date means closed.** An open review with a
  closing date would let "days to closure" be computed for a review that has not
  finished.
* **The vocabularies are closed sets** — an unknown severity, category, person kind or
  review status is refused by name.

Eight indicators read it. Three are rates per 1,000 inpatient bed-days, because that is
how PSQ.3 reports them and `patient_days` already counts the denominator:
`patient_falls`, `pressure_ulcers`, `medication_errors`. Five are plain counts, because
there is no denominator this product can count for them: `sentinel_events`,
`wrong_patient_events`, `look_alike_sound_alike`, `needle_stick_injuries` and
`staff_injury_reports` — a staff-day denominator does not exist here, and a rate over a
denominator nobody counts is a number nobody can check.

The rate holds the same three states as the infection rates: **no bed-days is `None`**
(a hospital that recorded no inpatient day is not a hospital with no falls), **zero
bed-days is `None` too**, and **a real `0.0` is reported**, because no fall over a
denominator that exists is exactly the number the register is kept to produce.

A count cannot prove the register was opened: a ward that recorded nothing and a ward
that recorded no incidents both read zero. That is why the three rates divide by
bed-days — the denominator says whether anybody was counted at all — and why the five
counts are labelled as counts of what was recorded.

What this did **not** unlock at the time: return to theatre and theatre utilisation
still needed a theatre list (B126 supplied one), consent completeness needs a procedure
master, and surgical site infection still needs the `ssi` site in the surveillance
register.

## The consent register: a decision, not a form (B124)

The "Records and consent" family was short of exactly one thing, and it was the one
`docs/NABH-PSQ3.md` ranked third: certificate issuance was already recorded, but not
the consent that should precede a procedure.

`Consent` is that register — one row per decision, saying which patient it was for,
which episode it belongs to (an admission **or** a visit, never neither and never both),
what it authorised, whether it was obtained, refused or withdrawn, when, who took it
and who witnessed it.

Five rules are database constraints, not conventions:

* **Exactly one episode.** A consent authorises something for somebody at a time. With
  no episode it cannot be checked against a discharge; with both it cannot say which
  one it covered.
* **A procedure consent names the procedure.** HHMS keeps no procedure master — that is
  the theatre-list gap, recorded separately — so the name is the consenting clinician's
  own words. A weaker denominator than a coded one, and named as such rather than
  implied away.
* **HIV testing and research consents carry a witness.** The two types where Indian
  practice expects a witness to the consent itself. A blank witness on a procedure
  consent is a fact the register records, not a row it refuses.
* **Withdrawn means withdrawn on a date, and a date means withdrawn.** A withdrawn
  consent with no day would count as live forever.
* **A withdrawal cannot precede the consent it withdraws**, and the vocabularies are
  closed sets.

Three indicators read it. `consent_coverage_inpatient` is the share of inpatient
episodes discharged in the period with at least one consent on file, in **any** status —
a refused consent is a documented decision, and the register's job is the record, not
the answer. It holds the same three states as every other rate here: **no discharged
episodes is `None`** (a month with no discharge is not a month in which nobody
consented), **episodes with no consent at all is a real `0.0`** (the figure a records
audit exists to surface), and a cancelled discharge is not an episode at all.
`consents_recorded` and `consent_refusals` are counts, labelled as counts, because the
coverage figure is the one that says whether the register was opened.

What the family still cannot report: **medical record completeness** (there is no
per-record completeness check) and **certificate turnaround** (issuance is counted, not
timed). Both are named in `app/core/psq3.py` rather than glossed.

## The zero that is not a zero

An infection family with no surveillance register reports **nothing**, not zero. A
hospital with no ventilators has no VAP rate; a hospital that never counted also has
no VAP rate, and the two must not look the same on a report. Every family above with
`data_held: false` is reported as unavailable, with the reason, rather than as a zero.

This is the same rule the indicator spine follows: a ratio with an empty denominator
is `None`, never `0`.

## The feedback register: what a patient said (B125)

The patient experience family was the one family holding no data at all, and the table
`docs/NABH-PSQ3.md` ranked fourth is what it was waiting for.

`Feedback` is one row per thing a patient - or the person with them - said: whether it
was a complaint, a compliment or a suggestion, how it reached the hospital, the
category when it was a complaint, the rating when one was given, when it arrived, and
where the response has got to.

Three decisions worth stating, because each one changes a number:

* **A patient is optional.** A suggestion-box slip names nobody, and a register that
  refused anonymous feedback would collect only the feedback people were willing to
  sign.
* **A rating is optional, and the mean is over the ratings given**, with the count
  reported beside it. An unrated complaint averaged in as a zero would report a
  dissatisfaction nobody expressed, and one five-star row would read as a satisfied
  ward.
* **A resolution is counted in the month it was closed**, not the month the complaint
  arrived, because the work happened when it was closed. The resolution rate therefore
  divides two different sets of events and can read above 100 in a month that clears a
  backlog - `complaints_received` and `complaints_resolved` are reported beside it for
  exactly that reason, and the figure is not smoothed away.

Five rules are database checks: a complaint carries a category and nothing else does;
the rating is a point on the declared one-to-five scale or nothing at all; resolved
means resolved on a date and by somebody; a resolution cannot precede the feedback it
answers; and a row never names both an admission and a visit.

## The theatre list: four things, one table (B126)

This document ended its ranked list with the most expensive item, and it was worth the
wait: "a theatre list with planned and actual times" was four missing things at once —
theatre utilisation, cancelled procedures, return to theatre, and the surgical-site
infection denominator the infection family had named as missing since B121.

`TheatreCase` is that list. One row per case booked into a theatre: the patient, the
admission when there is one, the theatre as the list writes it, the procedure in the
surgeon's words, the slot it was **booked** into and the times it actually **ran**.

Six rules are database constraints, not conventions:

* **Performed means it ran**: both actual times, or neither. A case with a start and no
  end is still in theatre, and this product has no "in progress" state to pretend
  otherwise with.
* **Cancelled means cancelled for a reason**, and nothing else carries one — a
  cancellation nobody explained cannot be learned from.
* **The booked slot is a window that ends after it starts**, and so is the actual slot.
* **The vocabularies are closed sets**: `scheduled`, `performed`, `cancelled`; and
  `patient`, `surgeon`, `theatre_unavailable`, `infection`, `other`.

Two things the table deliberately does not require, both for the same reason — a list
that refused them would report the wrong population:

* **An admission is optional.** A day-care procedure under local anaesthetic is a real
  procedure and belongs in the SSI denominator. The admission is required only for the
  one question that cannot be answered without it: return to theatre.
* **A theatre master and a procedure master do not exist here**, so `theatre` and
  `procedure` are the words the list uses. Inventing a code list would put a second
  source of truth beside the one the hospital already keeps.

Six indicators read it. `theatre_cases` counts the procedures that actually ran — the
SSI denominator — and `return_to_theatre` counts a second operation on the same
admission inside thirty days, measured against the operation before it, with
`return_to_theatre_rate` over the procedures performed. `theatre_cancellations` counts
the cancelled cases booked into the period, and `theatre_cancellation_rate` divides them
by the cases **decided** — performed or cancelled. A case still sitting as `scheduled`
is not a cancellation and not a success, and counting it either way would move the rate
on the strength of a booking nobody has attended yet.

The two figures that could most easily lie are the ones stated most plainly:

* **Utilisation is booked-time utilisation.** It divides the minutes a booked case
  actually ran by the minutes those cases were booked for. It is **not** the share of
  the theatre's opening hours, because this product keeps no session calendar, and
  dividing by a day length it had invented would be a number an assessor could not
  check. A cancelled case lowers the figure, which is the point: its slot was booked
  and idle. Above 100 is possible and is not smoothed — a list that ran over its slots
  used more time than it booked.
* **No booked minutes is `None`, not `0%`.** A month with no list is not a month of
  idle theatres. Nothing decided is `None` for the same reason: a list of future
  bookings has no cancellation rate because none has happened.

What is still missing here is one thing, and it is not a table: the theatre's opening
hours, so the utilisation figure is booked-time utilisation and not a share of a day
length this product would have had to invent. The `ssi` value in `InfectionEvent.site`
arrived at B127, so the surgical site infection the denominator was waiting for now
reports.

## The `ssi` site: the fifth infection indicator (B127)

The infection family's last gap was one value in one column. `InfectionEvent.site` held
`vap`, `cauti` and `bsi`, and a surgical site infection had nowhere to be recorded — so
the family had its denominator (`theatre_cases`, B126) and no numerator.

`ssi` joins the vocabulary, and the vocabulary is now a **database check** rather than a
convention: a site string no rate selects would sit in the register and never appear in
an indicator, which is the sort of silence a register is supposed to break. SQLite
cannot add a constraint in place, so migration `0053_ssi_site_vocabulary` rebuilds the
table in batch mode from an explicit definition of the old one — reflection on SQLite
does not carry constraint names, and a rebuild that renamed the unique key or dropped an
index would drift the schema away from the model silently.

`ssi_rate` divides the register's `ssi` cases by the procedures performed, **per 100
operations** rather than per 1,000 device-days, because that is how a surgical site
infection is reported. It is declared outside `INFECTION_RATES` on purpose: that table
maps a site to a device-day column, and a caller who found `ssi` in it would divide a
wound by a device nobody was on.

Two honest limits, stated rather than smoothed:

* **The two halves are not the same population.** An infection that begins this month
  may follow an operation performed last month — the same mismatch `return_to_theatre`
  carries, and for the same reason. Both counts stay reportable beside the rate.
* **No procedures is `None`, not `0%`.** `theatre_cases` cannot tell a theatre list that
  was never kept from a month with no operations, so zero is read as no exposure. A case
  recorded against zero exposure is a data problem for a person to resolve.

## What would move each family

Ordered by cost, cheapest first.

1. ~~**Discharge timestamp**~~ — done. The timestamp already existed on `Discharge`;
   what was added is the outcome, which unlocked mortality and DAMA. Length of stay
   and re-admission came free once the right table was read.
2. ~~**Incident register**~~ — done at B123. `Incident` is one table with patient or
   staff, category, severity, review and closure, and it unlocked three families at
   once: patient safety, staff safety and the rest of medication safety.
3. ~~**Consent register**~~ — done at B124. `Consent` is one row per decision: which
   patient, which episode, what it authorised, whether it was obtained, refused or
   withdrawn, when, who took it and who witnessed it. It moves the records and consent
   family from "no consent is recorded anywhere" to "consent on file per discharged
   episode, and every refusal and withdrawal counted". What it does **not** close:
   consent completeness in the NABH sense divides by procedures, and this product keeps
   no procedure master, so a procedure consent carries the procedure in the consenting
   clinician's words.
4. ~~**Feedback and complaints register**~~ — done at B125. `Feedback` is one row per
   thing a patient said: complaint, compliment or suggestion, the channel it arrived on,
   the category a complaint carries (and nothing else does), the rating on a one-to-five
   scale where one was given, and whether and when it was resolved and by whom. It moves
   the patient experience family from "nothing in this product records what a patient
   thought" to satisfaction and complaints received, resolved and their rate. What it
   does **not** do: it does not require a patient (a suggestion-box slip names nobody) and
   it does not treat an unrated complaint as a zero.
5. ~~**Infection surveillance**~~ — done. The **device-day census** it needed is in
   (`DeviceDay` → `ventilator_days`, `catheter_days`, `central_line_days`), patient days
   are counted (`patient_days`), the register (`InfectionEvent`) supplies who was
   infected, with what and when, and the hand hygiene audit
   (`HandHygieneObservation`) supplies the compliance rate. Four of the five indicators
   reported at the time; the fifth — surgical site infection — needed a procedure list
   this product did not keep then, and B126 built it (`theatre_cases`), so B127's `ssi`
   site made it five.
6. ~~**Theatre list**~~ — done. `TheatreCase` (B126) is one row per booked case with
   the slot it was booked into and the times it actually ran: `theatre_cases` is the
   procedure count, `theatre_utilisation` the share of booked minutes used,
   `theatre_cancellations` and `theatre_cancellation_rate` the cancellations, and
   `return_to_theatre` the second operation on the same admission inside thirty days.
   What is still missing is the theatre's opening hours (so utilisation is booked-time
   utilisation); the `ssi` site in `InfectionEvent` arrived at B127.

## What this means for a sales conversation

A hospital can be told, today and without exaggeration: HHMS produces thirty-eight
live indicators across nine complete PSQ.3 families, counts the bed-days every safety
rate divides by and the theatre minutes every utilisation figure divides by, and tells
you honestly which of the remaining two it cannot yet support and why. That is a better
position than a dashboard of numbers whose definitions nobody can check.
