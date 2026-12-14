# Changelog

## Unreleased — 2026-12-14 (B128)

**A rate now carries the two numbers it divides, so a zero can be read.**

B127 made the infection family whole and left the oldest defect in the reporting layer
untouched: `compute()` returned `value` and nothing else. So the dashboard printed
`0.0` per 1,000 ventilator-days for a ward that had no infection and for a ward where
nobody was ever on a ventilator, and `count_infection_cases`'s docstring — "the report
carries the case count and the exposure separately", true since B121 — was a promise
the report did not keep.

- **Every infection rate reports its halves.** `vap_rate`, `cauti_rate`, `bsi_rate` and
  `ssi_rate` now carry `parts: {cases, exposure, exposure_name, per}` beside `value`:
  the cases the register supplied, the exposure they were divided by, the name of what
  that exposure counts (`ventilator_days`, `procedures`, …), and the scale (1,000
  device-days, 100 procedures). `IndicatorRead` carries the field, so the API does too.
- **One read, so the quotient and its halves cannot disagree.** `_infection_parts()`
  reads both halves once; `compute()` derives the value from that same call instead of
  running the computer again, and the four public rate functions keep their float
  signature by deriving it the same way. A report cannot show a rate divided by one
  denominator beside an exposure read a moment later.
- **`None` and `0.0` stay distinguishable.** No census at all reports
  `exposure: None`; a census that recorded nobody on the device reports `0.0`. Both make
  the rate unavailable — and only the parts let a reader tell "nobody counted" from
  "nobody was on it". A case recorded against no exposure is now visible as what it is:
  a data problem, not a rate.
- **Nothing else grew a key.** An indicator that is not a quotient over a countable
  exposure keeps exactly the report shape it had; a test pins the key set.

**Measured:** 12 new tests in `test_batch128_infection_parts.py`, and five mutations each
red on exactly its own test (the parts dropped from the report; SSI scaled per 1,000
instead of per 100; the device exposure losing its column name; the quotient always
taking the device path; an unkept census read as zero exposure). Full suite 1491 → 1503
passed, 3 skipped. `ruff check` holds at the 1185 baseline — the new file adds no
finding.

