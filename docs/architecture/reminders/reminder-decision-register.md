# Paced — Reminder delivery decisions
Phase 05.9 | Approved 2026-12-18

| ID | Option | Decision | Consequence |
|---|---|---|---|
| RD01 | B | Backend-authoritative triggers + frontend timers | One resolver; no persistent scheduled jobs for V1. |
| RD02 | B | Bounded synchronization + local timers | Discover a limited window, observe and revalidate immediately before claiming. |
| RD03 | B | Continuous pre-trigger session evidence | No retrospective delivery, even within grace. |
| RD04 | B | Atomic PostgreSQL claims, account-wide | Competing tabs/devices cannot independently obtain admission for the same logical trigger. |
| RD05 | B | BroadcastChannel + backend enforcement | Best-effort same-browser coordination, server uniqueness remains authoritative. |
| RD06 | B | Immediate mutation-driven reconciliation | Invalidate affected projections after commit and recheck current effective eligibility. |
| RD07 | B | Focus-aware in-app and desktop delivery | Focused in-app, background desktop only when available/permitted. |
| RD08 | B | Temporary PostgreSQL storage and cleanup | Separate technical observation/claim data, no notification history. |

Product behavior remains [#27](https://github.com/matias910/Paced/issues/27), [#28](https://github.com/matias910/Paced/issues/28), [recurrence requirements](../../requirements/recurrence-v1.md) and [handoff](../../design/handoff.md). No snooze, history, read/unread, email/push or closed-app delivery. DB/RE/API/AUTH/BE/FE approvals remain unchanged.

Derived candidates requiring review/proof: 5-minute query horizon, 15-second synchronization, observation gap/expiry thresholds, 24-hour claim retention after final eligibility expiry, technical schemas and proposed three operations, logical trigger/semantic revision, and the eligible-zone/DST/retention mechanics for FR04's approved account-wide all-day entitlement. Also verify bounded query algorithm, transaction ordering, browser lifecycle/permission and cleanup behavior. G1–G4 not verified. No model, migration, route or production implementation approved by this document.
