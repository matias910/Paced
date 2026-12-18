# Paced V1 — Authentication technical data model
Phase 05.6 candidate, outside nine-table domain ERD (DB05). No executable DDL or migrations. Models and names proposed; Django framework tables have their native keys. Keep users UUID/email/encoded password baseline unchanged; finalize custom user and auth schema *before* first migration. See [security architecture](security-architecture.md).

```mermaid
erDiagram
    USERS ||--|| ACCOUNT_SECURITY : epoch
    USERS ||--o{ AUTHENTICATED_SESSIONS : owns
    DJANGO_SESSION ||--o| AUTHENTICATED_SESSIONS : native
    USERS o|--o{ RECOVERY_CHALLENGES : real_or_decoy
    USERS ||--o{ RESET_GRANTS : owns
    RECOVERY_CHALLENGES ||--o| RESET_GRANTS : issues
    RECOVERY_CHALLENGES ||--o| RECOVERY_MAIL_OUTBOX : sends
    USERS o|--o{ AUTH_RATE_BUCKETS : optional_owner
```

Six proposed Paced technical tables + Django's native session table. No duplicate users, credentials or JWT tables. Additional Django admin/permissions/migration/framework relations depend on configured apps; not public resources. Account security epoch and mapping ensure revocation without scanning or decoding all native session rows.

## Native django_session
Django-managed DB session, native session_key string PK, session_data encoded framework payload, expire_date indexed. Do not manually replace framework storage with a custom UUID or expose session_data. Verify configured framework migration. Session data may include authenticated user id/hash/epoch context, no raw password or reset code. Session key secret; exclude from logs.

## account_security
| Field | PostgreSQL type | Constraints / meaning |
| --- | --- | --- |
| user_id | UUID | PK + FK users.id, 1:1, delete with account; created atomically at registration |
| auth_epoch | BIGINT | NOT NULL, default 1, >0; advance on password replacement/revocation-all |
| created_at | TIMESTAMPTZ | NOT NULL, backend |
| updated_at | TIMESTAMPTZ | NOT NULL, backend |

Exclusive fence for revocation-all/delete/issuance; shared fence ordinary authenticated mutations, see architecture. User password hash replacement and epoch change atomic. Created_at/updated_at not exposed to client.

## authenticated_sessions
| Field | PostgreSQL type | Constraints / meaning |
| --- | --- | --- |
| id | UUID | PK |
| user_id | UUID | FK users.id, NOT NULL; indexed for revocation |
| session_key | VARCHAR(40) candidate | FK django_session.session_key, UNIQUE NOT NULL; exact native type verified with installed framework |
| issued_auth_epoch | BIGINT | NOT NULL, >0, compare current account_security epoch |
| issued_at | TIMESTAMPTZ | NOT NULL |
| last_activity_at | TIMESTAMPTZ | NOT NULL, >= issued_at |
| absolute_expires_at | TIMESTAMPTZ | NOT NULL, > issued_at, default candidate issued+30d |
| idle_expires_at | TIMESTAMPTZ | NOT NULL, > issued_at, <= absolute_expires_at |

Set idle expiration min(last_activity_at+7d, absolute); check both server-side even if native session not yet cleaned. Index expiry dates, user_id; session key is credential-linked internal value. Constraint FK cascade metadata when native session deleted; user deletion service explicitly deletes associated native sessions, not merely metadata. Recheck owner/epoch/current mapping on every authorized request to reject orphan native rows. Native Django table has no user FK, so deleting user alone cannot guarantee removal of session payload. Avoid orphaned native authenticated data from delayed middleware writes; test cleanup/response ordering. No session listing UI in V1.

## recovery_challenges
| Field | PostgreSQL type | Constraints / meaning |
| --- | --- | --- |
| id | UUID | PK UUID4 opaque challenge handle; not reset authority |
| user_id | UUID | Nullable FK users.id (null decoy); delete with real account |
| target_digest | BYTEA | NOT NULL, 32-byte HMAC of normalized email using separate server key, indexed |
| issued_auth_epoch | BIGINT | Nullable for decoy only; positive when real |
| code_digest | BYTEA | NOT NULL, 32-byte HMAC includes challenge ID and code |
| code_key_id | VARCHAR(64) | NOT NULL, external key identifier, no raw key |
| issued_at | TIMESTAMPTZ | NOT NULL |
| expires_at | TIMESTAMPTZ | NOT NULL, issued+10m |
| resend_after | TIMESTAMPTZ | NOT NULL, issued+60s |
| invalid_attempts | SMALLINT | NOT NULL 0..5 |
| state | VARCHAR(16) | NOT NULL, active/verified/invalidated/expired/canceled |

Partial unique target_digest WHERE state='active' (service expires/invalidates old row before creation; do not use now() in index predicate). Serialize target row reissue via transaction/uniqueness retry, verified grants invalidated on resend. Existing and decoy responses shaped alike; decoy never issues valid grant. Use same keyed target for throttle and revocation/cleanup (domain-separate keys where appropriate). Target HMAC rotation strategy must handle active window consistently; key versioning for code, rotate target index via coordinated migration or dual lookup. Expired challenges purged after short operational TTL, ensure grants/outbox not usable; cleanup windows reviewed. No raw code/recipient logged.

## reset_grants
| Field | PostgreSQL type | Constraints / meaning |
| --- | --- | --- |
| id | UUID | PK |
| user_id | UUID | FK users.id NOT NULL |
| challenge_id | UUID | FK recovery_challenges.id UNIQUE NOT NULL |
| issued_auth_epoch | BIGINT | NOT NULL >0 |
| grant_digest | BYTEA | UNIQUE NOT NULL, 32-byte digest of high-entropy opaque grant |
| issued_at | TIMESTAMPTZ | NOT NULL |
| expires_at | TIMESTAMPTZ | NOT NULL, issued+10m |
| consumed_at | TIMESTAMPTZ | Nullable |
| revoked_at | TIMESTAMPTZ | Nullable |

Grant random 256-bit, raw returned once via TLS; digest can use SHA-256 because input high entropy, or domain-separated keyed digest. User/epoch must match real verified challenge (service, candidate composite FK for real references). At most one grant per challenge; expiry, consumed/revoked mutually exclusive valid state (service + checks). Atomically consume/password update under account lock; cancellation/resend/revocation invalidates. Reset grant not Django session, not owner credential. Remove when expired/used/canceled no longer needed; never store plaintext token.

## recovery_mail_outbox
Proposed secure delivery bridge required to decouple public neutral response from email provider and prevent plaintext persisted codes. Infrastructure choice 05.10.

| Field | PostgreSQL type | Constraints / meaning |
| --- | --- | --- |
| id | UUID | PK |
| challenge_id | UUID | FK recovery_challenges.id UNIQUE NOT NULL |
| encrypted_payload | BYTEA | NOT NULL while pending; AEAD ciphertext of necessary recipient/code using key outside DB; no plaintext |
| key_id | VARCHAR(64) | NOT NULL |
| created_at | TIMESTAMPTZ | NOT NULL |
| expires_at | TIMESTAMPTZ | NOT NULL, no later than challenge |
| state | VARCHAR(16) | pending/claimed/sent/failed/canceled |
| attempts | SMALLINT | NOT NULL >=0 |
| next_attempt_at | TIMESTAMPTZ | Nullable, bounded by expiration |
| claim_until | TIMESTAMPTZ | Nullable claim lease |
| completed_at | TIMESTAMPTZ | Nullable |

Need ciphertext nullable or hard-delete after terminal success/failure/cancel; candidate **nullable for terminal only**, CHECK pending/claimed implies ciphertext nonnull. Never retain plaintext, scrub ciphertext on terminal outcome. Bind AEAD associated data to challenge ID and expiry, unique nonce. Claim atomically, recheck live challenge/epoch before delivery, no retry after expiry/invalidation. Provider idempotency where supported; possible duplicate email from unknown send is harmless old/identical code, but bounded; do not send stale code intentionally. Outbox expires/purges; deletion removes it with challenge. No notification-history feature or recurrence worker implied.

## auth_rate_buckets
| Field | PostgreSQL type | Constraints / meaning |
| --- | --- | --- |
| id | UUID | PK |
| user_id | UUID | Nullable FK users.id; account-linked sensitive operations |
| operation | VARCHAR(40) | NOT NULL allowlisted operation (login/registration/recovery/change/delete) |
| scope_kind | VARCHAR(16) | NOT NULL email_digest/ip_digest/account/grant/challenge |
| scope_digest | BYTEA | NOT NULL 32-byte keyed digest with domain separation |
| window_start | TIMESTAMPTZ | NOT NULL |
| window_end | TIMESTAMPTZ | NOT NULL > window_start |
| count | INTEGER | NOT NULL >=0 |
| blocked_until | TIMESTAMPTZ | Nullable bounded temporary backoff |

UNIQUE (operation, scope_kind, scope_digest, window_start); expiry index on window_end/blocked_until. Use transactional counter reservation/UPSERT, enforce ceilings including concurrent requests; fixed-window boundary behavior and backoff algorithm proposed for Phase 05.7. For actual and nonexistent emails use same normalized target tracking; no raw IP/email unless explicit reviewed need. Account deletion removes directly linked and target-email buckets; shared IP aggregates remain short TTL and aren't account data access. Expire all short-lived buckets independent of cleanup correctness. Do not expose table or counter keys. No permanent lockout.

## Constraints and deletion order
- All owned FK links require owner equality (service and composite uniqueness where feasible). Account registration creates user + security row in transaction. Source/range graph remains domain candidate; do not duplicate technical auth model in logical domain ERD.
- Lock order candidate: account-security fence, authenticated session metadata, category/other domain aggregate locks, challenge/grant/bucket as appropriate; lock target-digest creation independently and avoid holding target locks while acquiring account fence in reverse order. Sensitive operations take exclusive account fence. Verify deadlock prevention, concurrent resend vs reset, password change vs login, and phase05.7 service discipline before freeze.
- Delete/reset/change under exclusive fence: revoke authenticated mapping/native session rows and reset grants/codes/outbox; deletion also domain rows/dependent idempotency/reminder claims, own rate counters and security record, user last. No orphaned native user session rows; cleanup not correctness mechanism. FK block or any failure rolls back; delayed side effects no access after commit. Decoy and shared aggregate TTL policy reviewed later. Account deletion backups separate.
