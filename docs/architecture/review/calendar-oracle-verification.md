# Phase 06.1 — Finite calendar oracle evidence

- Scope: isolated pure Python reference, contributing to G2/G3 and issue #4.
- Owner: Matías; consolidation review prepared with AI assistance.
- Base revision: `1088ddf18483a57e94957dae005bb806010147c9` (PR #66).
- Prior implementation: daily (#59, #60), weekly (#64), monthly (#65), yearly (#66).
- Consolidation: issue #67. No production recurrence code or persistence changes.

## Reproduce

From `backend/`, using the project's installed development dependencies and Python:

```bash
python --version
python -m ruff --version
python -m ruff format --check .
python -m ruff check .
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD" python -m pytest \
  -c /dev/null -p no:django -p no:cacheprovider tests/verification/ -q
```

The isolated command intentionally disables Django integration and uses only the
pure calendar suite. It needs no database or secret environment variables.
The normal backend and frontend CI workflows remain required separately.

Actual isolated run on 2026-12-23: Linux, Python 3.13.18, Ruff 0.17.7,
pytest 8.4.2; 17 files formatted, lint clean, 100 passed (0.08 s).
The run used a scratch copy of the merged baseline plus the test changes.

## Deterministic evidence

Inputs and expected outputs are versioned in
[the verification test suite](../../../backend/tests/verification/test_calendar_oracle.py).

| Frequency | Cases | Covered boundaries |
| --- | ---: | --- |
| Daily | 21 | Inclusive horizon/end date, count, exact spacing, invalid ranges and date overflow |
| Weekly | 29 | Default/normalized weekdays, re-anchoring, partial weeks, interval, midweek count cutoff, limits and invalid selection |
| Monthly | 26 | Day anchoring, month-length and leap-year clamping, year rollover, exact month spacing, date.min/date.max, calendar exhaustion before count |
| Yearly | 24 | Month/day anchors, leap restoration, century rules, year spacing, calendar exhaustion before count |
| Total | 100 | All deterministic cases passed in the isolated run |

Consolidation checks additionally distinguish a February 28 anchor from
an end-of-month or leap-day anchor, verify that weekly count can stop
before the last selected weekday, and confirm that a monthly sequence
starting 2027-01-31 every 99 months yields 967 representable occurrences
through 9996-07-31 even when 999 are requested.

## Limitations and verdict

The four functions generate finite, date-only results bounded by horizon,
representable Python calendar dates, and optional count/end date. They
assume the documented typed inputs and are not API input validators.
They do not establish symbolic equivalence, stable occurrence identity or
survivor order, mapping ambiguity detection, composed source and exclusion
ranges, preview/commit parity, time-zone/DST behavior, database isolation,
concurrency, or production performance. No unbounded recurrence proof follows
from these examples.

Verdict: PASS for the isolated finite calendar suite; PR review and normal CI
remain required. G1–G4, schema freeze, and feature issues #4/#23 remain open.
