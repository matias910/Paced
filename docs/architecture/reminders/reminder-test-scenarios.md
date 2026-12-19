# Paced — Reminder acceptance and regression scenarios
Design-level scenarios only, not executed tests. Real PostgreSQL/pytest-django with independent connections and barriers for claim/lock tests; DRF utilities with CSRF enforcement; Vitest/RTL for coordinator; Playwright and actual desktop/browser/device manual checks (OS notification display cannot be proved by a mocked API). Preserve #27–28 and deferred #29–33.

| ID | Scenario | Expected |
|---|---|---|
| RT01 | Timed presets incl exactly start and 1d | Valid elapsed offset from start, not due time. |
| RT02 | All-day Off/default/custom local time | Floating date preserved, correct approved zone/time. |
| RT03 | Unscheduled/completed/excluded/suppressed | Ineligible. |
| RT04 | Recurring inherited/off/custom override | Exactly one effective reminder. |
| RT05 | Start outside discovery range with offset inside | Trigger discovered from bounded effective overlap. |
| RT06 | Moved-in schedule override / retired segment | Valid live effective trigger only, no duplicate. |
| RT07 | Indefinite lineage / high density | Bounded query, no unbounded enumeration or silently incomplete complete result. |
| RT08 | First observation strictly before trigger, uninterrupted | Eligible only after live claim. |
| RT09 | Open after trigger within 60s | No retrospective delivery. |
| RT10 | Reload/BFCache/freeze or lost sync evidence | No use of old observation; future only. |
| RT11 | Background throttle inside grace, continuity valid | Fresh claim required; no promise of precise timing. |
| RT12 | Trigger boundary / just before / grace end | No early or expired claims, explicit boundary tests. |
| RT13 | Client clock skew or clock change | Server time authoritative; no late display. |
| RT14 | Discovery/renewal unavailable, stale cache | Skip; no assumed eligibility. |
| RT15 | Same-browser concurrent tabs | One admission via PostgreSQL, best-effort focused priority. |
| RT16 | Two devices simultaneous claim | Account-wide single admission. |
| RT17 | BroadcastChannel blocked/lost messages | Server still prevents independent duplicate grants. |
| RT18 | New tab receives existing observer signal | Cannot inherit pre-trigger evidence. |
| RT19 | Claim transaction rollback | No consumed claim on known rollback; no display. |
| RT20 | Claim response lost/crash after commit | No admission replay or takeover, may miss alert. |
| RT21 | Grant arrives after grace or stale auth generation | Suppress display. |
| RT22 | Focused tab permission denied/unsupported | In-app remains eligible. |
| RT23 | Background denied/unsupported | No claim if no usable channel. |
| RT24 | Background granted, supported API | One immediate desktop attempt if eligible. |
| RT25 | Permission prompt on explicit enable | No prompt login, registration, open editor or initial page. |
| RT26 | Permission/focus changes between claim and display | Suppress incompatible grant; no second claim. |
| RT27 | OS notification API failure | No claim of actual delivery; no replay. |
| RT28 | Complete/delete/change reminder races with claim | Same aggregate locks; valid serialized outcome; known invalidation suppresses pending display. |
| RT29 | Reopen or re-enable past reminder | No retrospective delivery. |
| RT30 | Edit title/priority/category or split same identity/timing | No new entitlement merely due to version or segment change. |
| RT31 | Future trigger rescheduled, A->B->A | Approved semantic generation/dedupe verified, no silent rearm. |
| RT32 | Detach/stop/convert/restored slot | Canonical identity/state, no duplicate or phantom eligibility. |
| RT33 | Recurring this/following/all scope edits | Respect inheritance and effective state, bounded reconciliation. |
| RT34 | Cross-zone devices, DST gap/fold, travel | FR04 account-wide activity/date/local-time entitlement; backend resolves eligible device zone, first valid atomic claim wins; verify DST and retention bounds, no duplicate. |
| RT35 | Account switch/logout/reset/delete races | Valid fences, old observation invalid, no stale display. |
| RT36 | Cross-owner ref or session ref reuse / missing CSRF | Reject without data leak or mutation. |
| RT37 | Observe after evidence gap or away-and-back mutation | No obsolete continuity accepted. |
| RT38 | Claim and purge concurrently, late retry | No duplicate after premature cleanup; expired evidence denied. |
| RT39 | Account hard deletion | Technical rows removed with all owned data, others unaffected. |
| RT40 | Retention across last potential cross-zone grace | No expiry before last eligibility; bounded safe cleanup. |
| RT41 | Poll rate/throttle and bounded batch | No tight retry loops, load measured, stale/unavailable distinct. |
| RT42 | App closed or session never observed | No background/closed-app delivery, no missed backlog. |
| RT43 | Config and permission UX / no history | No history, snooze, read-unread or extra panel features. |
| RT44 | Logs and API responses | No secret/notification content in logs; no-store; structured denial, admission not display. |

RT29–34 and RT37–40 explicitly depend on reviewed semantic identity, timezone, retention and lock rules. G1–G4 not proven. No runtime tests have run.
