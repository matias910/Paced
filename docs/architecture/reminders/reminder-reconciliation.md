# Paced — Reminder lifecycle reconciliation

RD06 approved. Backend canonical recurrence resolver and atomic existing task/series mutations own eligibility. Existing configuration model unchanged; no independent scheduling records materialized for indefinite future. After successful commit invalidate affected reminder query families and same-tab timers immediately; broadcast nonsecret invalidation to siblings; other devices revalidate before claim. Network failure or stale projection never authorizes delivery. Account claim rows are consumed entitlements, not settings: do not delete prematurely.

| Operation | Effective reminder behavior | Delivery observation/claim behavior |
|---|---|---|
| Create scheduled | Off or valid config | Observe only eligible future trigger. |
| Create unscheduled | Cannot enable | No observation/claim. |
| Edit title/category/priority/effort | Unchanged reminder timing if not explicitly changed | No rearm from aggregate version change; refresh display projection. |
| Edit start/offset | Recalculate timed trigger | Invalidate obsolete context; observe newly eligible future trigger only. |
| Change schedule type/local time | Reconcile compatibility per existing editor rules | Invalidate relevant observation; no past-trigger catch-up. |
| Complete | Config retained per approved lifecycle; no pending eligibility | Skip claim, cancel local timer; consumed claim remains. |
| Reopen | Re-evaluate saved effective reminder | No past trigger rearm, future eligibility requires pre-trigger observation. |
| Delete task/occurrence/all series | Hard delete or suppress per approved scope | No eligibility; consumed claim retained until safe technical expiry. |
| Category delete | Uncategorized, reminder timing unchanged unless relevant context changes | Refresh projections, no rearm. |
| Edit occurrence this | Respect inherit/off/custom | Resolve effective config; invalidate only affected delivery context. |
| Edit following/all | Respect segment defaults and overrides | Reconcile affected live slices by canonical resolver, no infinite scheduling. |
| Structural split preserving identity/timing | Preserve effective reminder | Same logical claim entitlement; no segment-ID rearm. |
| Future slot invalidated by rule | Remove override/config as applicable | No claim for suppressed/removed slot; restoration policy needs identity proof. |
| Stop repeating/detach | Follow approved protected-state and reminder compatibility rules | Old occurrence no longer eligible where suppressed; independent result re-resolved; no accidental replay due to identity migration. |
| Move occurrence/task to Inbox | Unscheduled, reminder off | Clear timer/observation; no claim. |
| Duplicate draft | Compatible reminder copied to unsaved independent draft | No eligibility before save; new activity and future observation on committed save. |
| Convert task to series | FR02 requires explicit reopen before converting a completed standalone task; schedule is preserved on reopen | Canonical identity transition/dedup requires review, no double delivery; reconcile the approved guard with API implementation. |
| Theme/permission change | Saved reminder unaffected | Permission only changes channel availability; no rearm. |
| Logout/revocation | Saved config unaffected | Stop coordinator, invalidate observations for session; account claims retained. |
| Account destruction | Hard-delete all owned configuration/domain and technical data | Exclusive fence, observations and claims removed atomically; no stale response replay. |

Mutation service must not wait on network/browser while holding aggregate locks. Server revalidation makes stale references fail; precise invalidation/fencing of away-and-back changes and structural transitions remains G4 and G1–G3. Do not loop through unbounded virtual states to reconcile. Use bounded observed context or sufficient semantic revision proof; no universal root-version-based new entitlement. Any unclear product behavior requires owner approval, not guessed implementation. Confirmed domain write and claim serialized by same aggregate locks; if claim commits first, later mutation cannot guarantee recalling browser display. Known client invalidations suppress pending display; no assertion of absolute no-post-change race.
