# Paced — Temporary reminder technical data model

Separate from approved nine-table domain ERD, existing reminder configuration table and six-table authentication candidate. Two technical relations proposed, names/types/constraints not migrations or final schema. No additional notification entity, feed, history or permanent scheduled job. Use PostgreSQL and UUID keys consistent with DB01.

## reminder_observations (candidate)
| Column | Type | Meaning |
|---|---|---|
| id | UUID PK | Server-issued observation record identity. |
| owner_id | UUID FK users | Authenticated owner; cascade on hard account deletion. |
| authenticated_session_id | UUID FK authenticated_sessions | Session metadata UUID as in the security candidate; verify actual FK on freeze. |
| auth_epoch | BIGINT | Issued account-security epoch, positive. |
| observer_id | UUID | Random ephemeral document correlation; not credential. |
| activity_kind | VARCHAR | task or occurrence; allowlist. |
| activity_id | UUID | Canonical ID, virtual occurrence may lack persistent row. |
| trigger_digest | BYTEA | Canonical logical entitlement digest, server calculated. |
| context_digest | BYTEA | Effective trigger semantics, resolved instant/zone and relevant generation. |
| trigger_at | TIMESTAMPTZ | Server-resolved trigger instant. |
| first_observed_at | TIMESTAMPTZ | Server time strictly before trigger. |
| last_observed_at | TIMESTAMPTZ | Last contiguous authoritative renewal. |
| expires_at | TIMESTAMPTZ | No later than observation deadline and grace end. |

Candidate UQ on owner/session/observer/trigger digest with context binding, plus owner/session/expiry indexes. Verify FK owner equality, active epoch, first <= last < expiry, before-trigger first, finite deadlines computed with authoritative clock. Separate observation per document/effective trigger; an expired or disconnected observation cannot be revived for already-due trigger. New observation only for a currently eligible future trigger. No FK from virtual occurrence UUID to nonexistent row; every access resolves/validates owner and activity via canonical resolver. Delete/expire affected observation on relevant changes where tractable; correctness from authoritative revalidation and semantic context, not enumerating unbounded occurrence sets. If relevant mutation could change semantics away and back between polls, a semantic generation or mutation reconciliation fence (candidate, requires G4 proof) must prevent obsolete continuity; don't rely solely on identical current digest. No raw session cookie, credentials, task title or notification body persisted.

## reminder_delivery_claims (candidate)
| Column | Type | Meaning |
|---|---|---|
| id | UUID PK | Claim admission ID. |
| owner_id | UUID FK users | Account-wide scope; cascade on hard account deletion. |
| activity_kind | VARCHAR | task or occurrence. |
| activity_id | UUID | Canonical activity ID. |
| trigger_digest | BYTEA | Server-calculated logical entitlement key, nonnull. |
| trigger_at | TIMESTAMPTZ | Winning context trigger instant (not key partition). |
| admitted_at | TIMESTAMPTZ | Server time admission committed. |
| grant_expires_at | TIMESTAMPTZ | At most grace end; short immediate-display deadline. |
| expires_at | TIMESTAMPTZ | Technical retention expiry, after final possible eligibility. |

UQ(owner_id, trigger_digest), expiry index; key includes activity kind/ID and logical entitlement semantics, no session/device/zone partition. No grant replay, no claimed/delivered boolean implying OS result, no receipt endpoint or permanent log. Existence of committed row means admission consumed, even if response lost or display failed. Keep consumed claims despite task deletion, completion, config edit, session logout or observation cleanup for required duplicate-suppression TTL, with no task FK cascade that removes admission early. Owner hard deletion removes all owned technical rows. Activity IDs contain no title/body; protect as private data, no user-facing history.

Proposed 24h retention **after last possible eligibility expiry**, not blindly 24h after first admission. For timed trigger expiry = trigger+60s; for the FR04 account-wide all-day key, prove a bounded maximum grace end across eligible device zones and DST behavior. The account-wide entitlement policy is approved; the zone-resolution and retention calculation are not. Cleanup never deletes rows while a valid competing/reintroduced same entitlement could still be admitted, even after old trigger/zone changes. If a key's last eligibility cannot be bounded, fail closed or revise the model before freeze; no indefinite history requirement added. New logical trigger with genuinely distinct future semantics may qualify only under approved reconciliation policy. No resurrection of old entitlement by cleanup or delayed request. No claim validity tied to cleanup cadence.

## Locking and cleanup
Use approved [backend transaction order](../backend/backend-transaction-strategy.md): account/session fence, any required category lock, aggregate/root, then deterministic observation and claim locks/unique inserts. No earlier-rank acquisition or shared-to-exclusive upgrade from observation cleanup or grant. Rate limit reservations separate. Cleanup candidates acquired in small ordered batches, verify expiry and active transaction race, do not hold dependent locks and then request owner/aggregate fence; account deletion exclusive fence prevents new authorized claims. Observation renewal and cleanup race tests, unique conflict/rollback/failure injection and account deletion cleanup required. Cleanup runner and metrics Phase 05.10, no provider setup. No logging of cookies, credentials, observation tokens or private content. Retention/bounded trigger generation/storage and account deletion ordering still G4. No migrations.
