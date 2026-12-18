# Paced V1 — Recurrence architecture verification plan

Design-level scenarios, **NOT executed application tests**. Use Pytest pure calendar/identity tests, pytest-django + PostgreSQL integration tests, DRF tests for API conflicts later and Playwright for recurrence UI acceptance. Do not use SQLite to prove PostgreSQL locks/constraints. Use fixed clocks and explicit IANA zones. Source: [requirements](../../requirements/recurrence-v1.md).

## Approved requirement regression suite
| ID | Setup / action | Expected |
| --- | --- | --- |
| REC-01 | Monthly Jan 31, generate next 3 months | Feb 28/29, Mar 31, Apr 30; anchor unchanged. |
| REC-02 | Yearly Feb 29 | Non-leap years Feb 28, next leap year Feb 29. |
| REC-03 | Every 2 weeks, initial date excluded by weekdays | Earliest matching date re-anchors week; 2-week phase retained. |
| REC-04 | End date before actual first slot | Reject; no records. |
| REC-05 | Delete third of five slots | Four visible; fifth remains last, no sixth. |
| REC-06 | Move second slot beyond third; choose This and following | Original order boundary at second, not effective date. |
| REC-07 | Change rule and non-first calendar date | Only This and following enabled. |
| REC-08 | Structural rule removes overdue occurrence | Detached pending standalone with same effective schedule and overrides. |
| REC-09 | Rule removes completed occurrence | Detached completed standalone with historical schedule and completion timestamp. |
| REC-10 | Stop repeating before future completed slot | Future completed detached, pending subsequent removed; selected retained. |
| REC-11 | Move one recurring occurrence to Inbox | Independent unscheduled task; co-edited properties/status retained; original suppressed; no active reminder. |
| REC-12 | Delete category on segment and explicit occurrence override | All references cleared; explicit null override preserved; atomic. |
| REC-13 | Complete earliest upcoming pending | Next eligible pending representative immediately exposed. |
| REC-14 | Split monthly 31st pattern at Feb 28, rename | March 31, April 30; original UUIDs unchanged. |
| REC-15 | Timed DST gap/fold | First valid gap instant / earlier fold; actual duration preserved, display timezone conversion correct. |
| REC-16 | Search custom future title | Customized future slot included, effective title matches. |
| REC-17 | Rule removes currently active pending occurrence | Detach as pending, effective schedule unchanged. |

## Architecture regression suite
| ID | Layer | Setup/action | Expected |
| --- | --- | --- | --- |
| RA-01 | Unit | Same origin UUID and ISO date across repeated reads | Same UUIDv5 (use independently computed fixture); different origin or date differs. |
| RA-02 | Integration | Generate week twice, reload different display timezone | No new state rows; IDs unchanged, display instants converted, all-day floats. |
| RA-03 | Integration | Split daily finite 10 at slot 4 by title edit | Old slice 3, later 7 nominal; excluded slots count; copy identity matches pre-split. |
| RA-04 | Integration | Multiple nonstructural splits; edit All | All active slices apply explicit changed field, unrelated defaults and overrides unchanged. |
| RA-05 | Integration | Move slot 2 beyond slot 3 then edit suffix | Slot 2/3 logical ordering unchanged, no duplicate state. |
| RA-06 | Integration | Daily→Mon/Wed/Fri; unaffected exact date survivors | IDs, completion, override and exclusions correct; removed protected detached, future invalidation confirmed. |
| RA-07 | Integration | Individual excluded Tuesday, remove weekday then restore | Same birth identity suppressed; no state or reminder revival. Verify ancestry clipping. |
| RA-08 | Integration | Detached original, hard-delete detached standalone, remove/reintroduce rule | Original remains suppressed; independent deletion does not remove marker. |
| RA-09 | Integration | Explicit selected-anchor move to unused date | First target maps selected identity; old date later generated cannot consume same identity. |
| RA-10 | Design gate | Two source segments share date or anchor move collides | Fail-closed preview under proposed policy; no write. Review alternative product UX (G1). |
| RA-11 | Design gate | Structural replacement over segments with distinct unedited defaults | Correct transition mapping, preserve applicable defaults; ambiguous mapping flagged (G1). |
| RA-12 | Design gate | Source range narrowed through copies then rule reintroduces distant date | Never match outside selected scope; unique ancestry correspondence or reject preview (G2/G3). |
| RA-13 | Design gate | Delete this-and-following on never-ending series, then extend | Finite marker range, no per-slot rows; deleted birth coordinates stay suppressed; independent new slots according to confirmed rule (G2). |
| RA-14 | Integration | Complete at 08:00, change series to 10:00, reopen | Snapshot protects 08:00; reopen preserves it using override if needed and clears snapshot/completed_at. |
| RA-15 | Integration | Explicit edit completed schedule | Snapshot and explicit override updated together; status remains completed. |
| RA-16 | Integration | Segment-specific inherited reminder, split time/rule | Default config consistent, custom/off preserved; no duplicate effective reminder. |
| RA-17 | Integration | Ended/stopped segment occurrence moved far into future | Timeline includes moved-in effective overlapping occurrence; original period excludes it. |
| RA-18 | Unit/integration | Timed cross-midnight overlap both days; due==window_start | Include actual overlaps, exclude boundary-only; all-day floating unaffected. |
| RA-19 | Integration | Overdue exact count vs finite brute-force reference with moves, statuses, exclusions, snapshots and DST | Exact match; status filter/counters independent of calendar and pagination. |
| RA-20 | Integration | Completed result search/category/sort with multiple pages | Effective filter/group/sort first, deterministic UUID tie-break, no duplicate or omitted results. |
| RA-21 | PostgreSQL concurrency | Two requests using same root version, separate DB connections | One commits, stale mutation fails; no lost state. |
| RA-22 | PostgreSQL concurrency | Failure injected after new segment and before marker/reminder update | All records/root version roll back; no external effects before commit. |
| RA-23 | PostgreSQL concurrency | Retry detached task request after response loss | Same idempotency key returns original successful result; one detached task (API phase). |
| RA-24 | PostgreSQL integrity | Cross-user segment/source/category/state/anchor references; invalid reminder XOR | DB or authorized service rejects; no data leak. |
| RA-25 | PostgreSQL concurrency | Category deletion racing override and independent edits | No dangling FK, coherent versions, consistent lock order; independent roots not globally serialized. |
| RA-26 | Unit/property | Rank/select inverse, monthly leap, weekly interval, random finite rule comparisons | Match finite brute-force reference; split copy equivalence. |
| RA-27 | Design gate | Infinite rule overlap / nonmonotonic source order and ancestry DAG | Prove noncollision/identity order or reject without mutation; never enumerate infinity (G3). |
| RA-28 | Integration | Hard-delete complete lineage; previously detached independent task exists | All lineage data/technical records/reminders removed; detached task survives. |
| RA-29 | Read consistency | Concurrent update between segment/state queries | One mutually consistent result or retry; no fabricated empty/stale authoritative state. |
| RA-30 | Integration | User account deletion | Hard-delete owned tasks, categories, series, source/range relations, states and reminders, revoke sessions per security design. |

## Performance and test protocol
Use PostgreSQL separate test DB; separate connections/transactions and controlled barriers for race tests; verify row counts and versions after failure. Cover small/medium/large/stress sizes in architecture §8. Collect cold/warm query count, EXPLAIN (ANALYZE, BUFFERS) in test environment, wall time, peak application memory, correctness of exact counts. Include long lineage/source graph, multiple sparse overrides, ended segments, overlapping slices and dates near DST. Never claim speedups until measured. Set performance budgets with Phase 05.10–05.11 infrastructure/testing decisions.

Current verification: document/diagram consistency and rendering only. No Django, database migrations, query benchmarks or application tests run. G1–G3 remain explicit design review/proof gates.
