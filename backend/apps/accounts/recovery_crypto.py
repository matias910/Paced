"""Vetted cryptographic primitives for A08a recovery challenges, grants, and outbox.

Security invariants:
- Uses `cryptography.hazmat.primitives.ciphers.aead.AESGCM` (AES-256-GCM) with
  unique 96-bit CSPRNG nonces and AAD bound to `(challenge_id, expires_at, key_id)`.
- Uses CSPRNG (`secrets`) for 6-digit recovery codes and 256-bit reset grants.
- Uses domain-separated HMAC-SHA256 with independent external keys (never reusing
  Django's `SECRET_KEY` or `PACED_RATE_LIMIT_KEY`) and key identifiers (`key_id`)
  supporting key rotation.
- Never logs raw codes, grants, keys, or recipient email addresses.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
from dataclasses import dataclass
from datetime import datetime
from datetime import timezone as dt_timezone
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings

from apps.accounts.services import AccountError

MIN_HMAC_KEY_BYTES = 32
AES_256_KEY_BYTES = 32
AES_GCM_NONCE_BYTES = 12

TARGET_HMAC_DOMAIN = b"paced:recovery:target:v1\x00"
CODE_HMAC_DOMAIN = b"paced:recovery:code:v1\x00"
GRANT_DIGEST_DOMAIN = b"paced:recovery:grant:v1\x00"
OUTBOX_AAD_DOMAIN = "paced:recovery:outbox:v1"


class RecoveryCryptoError(AccountError):
    """Base error for recovery cryptography failures."""


class RecoveryCryptoConfigurationError(RecoveryCryptoError):
    """Raised fail-closed when external recovery keys are missing or invalid."""


class RecoveryCryptoKeyError(RecoveryCryptoError):
    """Raised when a referenced `key_id` cannot be resolved."""


class RecoveryOutboxTamperError(RecoveryCryptoError):
    """Raised when AEAD authentication fails (ciphertext, nonce, or AAD tampered)."""


@dataclass(frozen=True, slots=True)
class RecoveryOutboxPayload:
    recipient_email: str
    code: str


def _forbidden_secrets() -> set[bytes]:
    forbidden: set[bytes] = set()
    for attr in ("SECRET_KEY", "PACED_RATE_LIMIT_KEY"):
        val = getattr(settings, attr, "")
        if isinstance(val, str) and val:
            forbidden.add(val.encode("utf-8"))
    return forbidden


def _validate_hmac_key(raw_key: object, *, setting_name: str) -> bytes:
    if not isinstance(raw_key, str) or not raw_key.strip():
        raise RecoveryCryptoConfigurationError(
            f"{setting_name} must be configured as an independent non-empty secret."
        )
    key_bytes = raw_key.encode("utf-8")
    if len(key_bytes) < MIN_HMAC_KEY_BYTES:
        raise RecoveryCryptoConfigurationError(
            f"{setting_name} must be at least {MIN_HMAC_KEY_BYTES} bytes."
        )
    if key_bytes in _forbidden_secrets():
        raise RecoveryCryptoConfigurationError(
            f"{setting_name} must be independent from SECRET_KEY and rate-limit keys."
        )
    return key_bytes


def _decode_aes256_key(raw_key: object, *, setting_name: str) -> bytes:
    """Decode a 32-byte AES-256 key from 64-char hex or base64url."""
    if not isinstance(raw_key, str) or not raw_key.strip():
        raise RecoveryCryptoConfigurationError(
            f"{setting_name} must be configured as a 32-byte AES-256 key."
        )
    stripped = raw_key.strip()
    key_bytes: bytes | None = None
    if len(stripped) == 64:
        try:
            key_bytes = bytes.fromhex(stripped)
        except ValueError:
            key_bytes = None
    if key_bytes is None:
        try:
            padded = stripped + "=" * (-len(stripped) % 4)
            decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
            if len(decoded) == AES_256_KEY_BYTES:
                key_bytes = decoded
        except Exception:
            key_bytes = None

    if key_bytes is None or len(key_bytes) != AES_256_KEY_BYTES:
        raise RecoveryCryptoConfigurationError(
            f"{setting_name} must decode to exactly {AES_256_KEY_BYTES} bytes "
            "(64 hex characters or 32-byte base64url)."
        )
    if (
        key_bytes in _forbidden_secrets()
        or stripped.encode("utf-8") in _forbidden_secrets()
    ):
        raise RecoveryCryptoConfigurationError(
            f"{setting_name} must be independent from SECRET_KEY and rate-limit keys."
        )
    return key_bytes


def _validate_key_id(raw_key_id: object, *, setting_name: str) -> str:
    if (
        not isinstance(raw_key_id, str)
        or not raw_key_id.strip()
        or len(raw_key_id) > 64
    ):
        raise RecoveryCryptoConfigurationError(
            f"{setting_name} must be a non-empty key identifier (<= 64 chars)."
        )
    return raw_key_id.strip()


def _load_code_keyring() -> tuple[str, bytes, dict[str, bytes]]:
    active_id = _validate_key_id(
        getattr(settings, "PACED_RECOVERY_CODE_KEY_ID", ""),
        setting_name="PACED_RECOVERY_CODE_KEY_ID",
    )
    active_key = _validate_hmac_key(
        getattr(settings, "PACED_RECOVERY_CODE_KEY", ""),
        setting_name="PACED_RECOVERY_CODE_KEY",
    )
    keyring: dict[str, bytes] = {active_id: active_key}
    prev_raw = getattr(settings, "PACED_RECOVERY_CODE_PREVIOUS_KEYS", {})
    if isinstance(prev_raw, dict):
        for kid, kval in prev_raw.items():
            clean_id = _validate_key_id(
                kid, setting_name="PACED_RECOVERY_CODE_PREVIOUS_KEYS"
            )
            if clean_id not in keyring:
                keyring[clean_id] = _validate_hmac_key(
                    kval,
                    setting_name=f"PACED_RECOVERY_CODE_PREVIOUS_KEYS[{clean_id!r}]",
                )
    return active_id, active_key, keyring


def _load_target_key() -> bytes:
    code_key = getattr(settings, "PACED_RECOVERY_CODE_KEY", "")
    target_key = _validate_hmac_key(
        getattr(settings, "PACED_RECOVERY_TARGET_KEY", ""),
        setting_name="PACED_RECOVERY_TARGET_KEY",
    )
    if (
        isinstance(code_key, str)
        and code_key
        and target_key == code_key.encode("utf-8")
    ):
        raise RecoveryCryptoConfigurationError(
            "PACED_RECOVERY_TARGET_KEY must be independent from "
            "PACED_RECOVERY_CODE_KEY."
        )
    return target_key


def _load_outbox_keyring() -> tuple[str, bytes, dict[str, bytes]]:
    active_id = _validate_key_id(
        getattr(settings, "PACED_RECOVERY_OUTBOX_KEY_ID", ""),
        setting_name="PACED_RECOVERY_OUTBOX_KEY_ID",
    )
    active_key = _decode_aes256_key(
        getattr(settings, "PACED_RECOVERY_OUTBOX_KEY", ""),
        setting_name="PACED_RECOVERY_OUTBOX_KEY",
    )
    keyring: dict[str, bytes] = {active_id: active_key}
    prev_raw = getattr(settings, "PACED_RECOVERY_OUTBOX_PREVIOUS_KEYS", {})
    if isinstance(prev_raw, dict):
        for kid, kval in prev_raw.items():
            clean_id = _validate_key_id(
                kid, setting_name="PACED_RECOVERY_OUTBOX_PREVIOUS_KEYS"
            )
            if clean_id not in keyring:
                keyring[clean_id] = _decode_aes256_key(
                    kval,
                    setting_name=f"PACED_RECOVERY_OUTBOX_PREVIOUS_KEYS[{clean_id!r}]",
                )
    return active_id, active_key, keyring


def generate_recovery_code() -> str:
    """Generate a CSPRNG zero-padded 6-digit numeric recovery code."""
    return f"{secrets.randbelow(1_000_000):06d}"


def generate_reset_grant_token() -> str:
    """Generate a 256-bit CSPRNG opaque reset grant token."""
    return secrets.token_urlsafe(32)


def compute_target_digest(canonical_email: str) -> bytes:
    """Compute a 32-byte domain-separated HMAC-SHA256 digest of a canonical email."""
    key = _load_target_key()
    return hmac.new(
        key,
        TARGET_HMAC_DOMAIN + canonical_email.encode("utf-8"),
        hashlib.sha256,
    ).digest()


def compute_code_digest(
    *,
    challenge_id: UUID,
    code: str,
) -> tuple[bytes, str]:
    """Compute a 32-byte keyed HMAC-SHA256 digest bound to `(challenge_id, code)`."""
    active_id, active_key, _ = _load_code_keyring()
    msg = (
        CODE_HMAC_DOMAIN
        + str(challenge_id).encode("ascii")
        + b"\x00"
        + code.encode("ascii")
    )
    return hmac.new(active_key, msg, hashlib.sha256).digest(), active_id


def verify_code_digest(
    *,
    challenge_id: UUID,
    code: str,
    expected_digest: bytes,
    key_id: str,
) -> bool:
    """Constant-time verification of a 6-digit recovery code using its `key_id`."""
    if not isinstance(code, str) or len(code) != 6 or not code.isdigit():
        return False
    _, _, keyring = _load_code_keyring()
    key = keyring.get(key_id)
    if key is None:
        raise RecoveryCryptoKeyError(f"Unknown recovery code key_id: {key_id!r}")
    msg = (
        CODE_HMAC_DOMAIN
        + str(challenge_id).encode("ascii")
        + b"\x00"
        + code.encode("ascii")
    )
    computed = hmac.new(key, msg, hashlib.sha256).digest()
    return hmac.compare_digest(computed, bytes(expected_digest))


def compute_grant_digest(raw_grant: str) -> bytes:
    """Compute a 32-byte domain-separated SHA-256 digest for a 256-bit reset grant."""
    return hashlib.sha256(GRANT_DIGEST_DOMAIN + raw_grant.encode("utf-8")).digest()


def _build_outbox_aad(
    *, challenge_id: UUID, expires_at: datetime, key_id: str
) -> bytes:
    utc_exp = expires_at.astimezone(dt_timezone.utc).isoformat()
    return f"{OUTBOX_AAD_DOMAIN}|{challenge_id}|{utc_exp}|{key_id}".encode("utf-8")


def encrypt_outbox_payload(
    *,
    challenge_id: UUID,
    expires_at: datetime,
    recipient_email: str,
    code: str,
) -> tuple[bytes, str]:
    """Encrypt `(recipient_email, code)` with AES-256-GCM bound to challenge AAD."""
    active_id, active_key, _ = _load_outbox_keyring()
    nonce = os.urandom(AES_GCM_NONCE_BYTES)
    aad = _build_outbox_aad(
        challenge_id=challenge_id,
        expires_at=expires_at,
        key_id=active_id,
    )
    plaintext = json.dumps(
        {"recipient_email": recipient_email, "code": code},
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    ciphertext = AESGCM(active_key).encrypt(nonce, plaintext, aad)
    return nonce + ciphertext, active_id


def decrypt_outbox_payload(
    *,
    challenge_id: UUID,
    expires_at: datetime,
    key_id: str,
    encrypted_payload: bytes,
) -> RecoveryOutboxPayload:
    """Decrypt and authenticate an outbox payload; fail closed on any tampering."""
    raw = bytes(encrypted_payload)
    if len(raw) <= AES_GCM_NONCE_BYTES + 16:
        raise RecoveryOutboxTamperError("Outbox ciphertext is truncated or malformed.")

    _, _, keyring = _load_outbox_keyring()
    key = keyring.get(key_id)
    if key is None:
        raise RecoveryCryptoKeyError(f"Unknown recovery outbox key_id: {key_id!r}")

    nonce = raw[:AES_GCM_NONCE_BYTES]
    ciphertext = raw[AES_GCM_NONCE_BYTES:]
    aad = _build_outbox_aad(
        challenge_id=challenge_id,
        expires_at=expires_at,
        key_id=key_id,
    )
    try:
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, aad)
    except InvalidTag as exc:
        raise RecoveryOutboxTamperError(
            "Outbox AEAD authentication failed (ciphertext or AAD tampered)."
        ) from exc

    try:
        parsed = json.loads(plaintext.decode("utf-8"))
        recipient_email = parsed["recipient_email"]
        code = parsed["code"]
        if not isinstance(recipient_email, str) or not isinstance(code, str):
            raise ValueError("Invalid payload field types.")
    except Exception as exc:
        raise RecoveryOutboxTamperError(
            "Decrypted outbox payload is malformed."
        ) from exc

    return RecoveryOutboxPayload(recipient_email=recipient_email, code=code)
