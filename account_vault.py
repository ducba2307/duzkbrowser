"""Social Account Vault & RFC 6238 TOTP 2FA generator for CloakBrowserApp."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
import struct
import time
from typing import Callable

ACCOUNT_STATUSES: tuple[str, ...] = (
    "Live",
    "Đang nuôi",
    "Checkpoint",
    "Hạn chế",
    "Die",
)

ACCOUNT_FIELDS: tuple[str, ...] = (
    "account_username",
    "account_email",
    "account_password",
    "account_2fa_secret",
    "account_recovery_email",
    "account_status",
    "channel_url",
    "last_warmed_at",
)

_SECRET_FIELDS: tuple[str, ...] = ("account_password", "account_2fa_secret")
_METADATA_FIELDS: tuple[str, ...] = (
    "account_username",
    "account_email",
    "account_recovery_email",
    "account_status",
    "channel_url",
    "last_warmed_at",
)

_WHITESPACE_OR_HYPHEN_RE = re.compile(r"[\s-]+")
_ENCRYPTED_PREFIXES: tuple[str, ...] = (
    "enc:",
    "ENC:",
    "dpapi:",
    "DPAPI:",
    "vault:",
    "VAULT:",
    "encrypted:",
    "CRYPT:",
)
_DPAPI_B64_PREFIX = "AQAAANCMnd8"


def _decode_base32_secret(cleaned: str) -> bytes:
    """Decode a cleaned uppercase Base32 string into raw key bytes."""
    padded = cleaned if "=" in cleaned else cleaned + "=" * ((8 - len(cleaned) % 8) % 8)
    try:
        raw = base64.b32decode(padded, casefold=False)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Secret TOTP không phải chuỗi Base32 hợp lệ.") from exc
    if not raw:
        raise ValueError("Secret TOTP không được để trống.")
    return raw


def normalize_totp_secret(secret: str) -> str:
    """Strip spaces/hyphens, uppercase, and validate a Base32 TOTP secret."""
    if not isinstance(secret, str):
        raise ValueError("Secret TOTP phải là chuỗi.")
    cleaned = _WHITESPACE_OR_HYPHEN_RE.sub("", secret).upper()
    if not cleaned:
        raise ValueError("Secret TOTP không được để trống.")
    _decode_base32_secret(cleaned)
    return cleaned


def generate_totp(
    secret: str,
    for_time: float | None = None,
    step: int = 30,
    digits: int = 6,
) -> tuple[str, int]:
    """Generate an RFC 6238 HMAC-SHA1 TOTP code and remaining seconds (1..step).

    Returns ``(otp_code, seconds_remaining)``.
    Raises ``ValueError`` on empty/invalid Base32 secret or invalid parameters.
    """
    if isinstance(step, bool) or not isinstance(step, int) or step <= 0:
        raise ValueError("step phải là số nguyên dương.")
    if isinstance(digits, bool) or not isinstance(digits, int) or not (1 <= digits <= 10):
        raise ValueError("digits phải nằm trong khoảng 1..10.")

    if for_time is None:
        current_time = time.time()
    elif isinstance(for_time, bool) or not isinstance(for_time, (int, float)):
        raise ValueError("for_time phải là số.")
    else:
        current_time = float(for_time)

    if current_time < 0:
        raise ValueError("for_time không được âm.")

    normalized = normalize_totp_secret(secret)
    key = _decode_base32_secret(normalized)

    timestamp_int = int(current_time)
    counter = timestamp_int // step
    remaining = step - (timestamp_int % step)

    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    otp = str(code_int % (10**digits)).zfill(digits)
    return otp, remaining


def _is_already_encrypted(value: str) -> bool:
    """Detect DPAPI blobs or explicitly prefixed ciphertext to avoid double-encryption."""
    if not value:
        return False
    if value.startswith(_ENCRYPTED_PREFIXES):
        return True
    if value.startswith(_DPAPI_B64_PREFIX) and len(value) >= 32:
        try:
            decoded = base64.b64decode(value.encode("ascii"), validate=True)
            # DPAPI v1 header starts with version=1 (01 00 00 00) and provider GUID
            return len(decoded) >= 24 and decoded[:4] == b"\x01\x00\x00\x00"
        except (binascii.Error, UnicodeEncodeError, ValueError):
            return False
    return False


def apply_account_fields(
    profile: dict,
    fields: dict,
    encrypt_fn: Callable[[str], str] | None = None,
    *,
    partial: bool = False,
) -> dict:
    """Populate social account fields on ``profile`` and optionally encrypt secrets.

    ``encrypt_fn`` defaults to pass-through when ``None``. Existing secret values
    on ``profile`` are preserved untouched if omitted from ``fields``; provided
    secret values are encrypted only when non-empty and not already encrypted.
    Use ``partial=True`` when ``profile`` is a patch: omitted fields are then left
    out entirely, so merging the patch cannot blank stored credentials.
    """
    if not isinstance(profile, dict):
        raise TypeError("profile phải là dict.")
    if fields is None:
        fields = {}
    if not isinstance(fields, dict):
        raise TypeError("fields phải là dict.")

    if not partial:
        for key in ACCOUNT_FIELDS:
            profile.setdefault(key, "")

    for key in _METADATA_FIELDS:
        if key in fields:
            raw_val = fields[key]
            profile[key] = "" if raw_val is None else str(raw_val).strip()

    for key in _SECRET_FIELDS:
        if key not in fields:
            continue
        raw_val = fields[key]
        if raw_val is None:
            profile[key] = ""
            continue
        val = str(raw_val)
        if key == "account_2fa_secret":
            val = val.strip()
        if not val:
            profile[key] = ""
            continue
        if encrypt_fn is not None and not _is_already_encrypted(val):
            profile[key] = encrypt_fn(val)
        else:
            profile[key] = val

    return profile


def read_account_secrets(
    profile: dict,
    decrypt_fn: Callable[[str], str] | None = None,
) -> dict[str, str]:
    """Return decrypted ``account_password`` and ``account_2fa_secret`` from ``profile``."""
    source = profile if isinstance(profile, dict) else {}
    out: dict[str, str] = {}
    for key in _SECRET_FIELDS:
        raw_val = source.get(key, "")
        val = "" if raw_val is None else str(raw_val)
        if not val:
            out[key] = ""
        elif decrypt_fn is not None:
            out[key] = decrypt_fn(val)
        else:
            out[key] = val
    return out


def mask_secret(value: str) -> str:
    """Return ``''`` if empty, otherwise a length-preserving/capped masked preview."""
    if not value:
        return ""
    text = str(value)
    length = len(text)
    if length <= 4:
        return "*" * length
    if length <= 8:
        return f"{text[0]}{'*' * (length - 2)}{text[-1]}"
    return f"{text[:2]}{'*' * min(length - 4, 8)}{text[-2:]}"


def extract_account_summary(profile: dict) -> dict:
    """Return safe display metadata for an account profile without raw secrets."""
    source = profile if isinstance(profile, dict) else {}
    return {
        "account_username": str(source.get("account_username") or ""),
        "account_email": str(source.get("account_email") or ""),
        "account_recovery_email": str(source.get("account_recovery_email") or ""),
        "account_status": str(source.get("account_status") or ""),
        "channel_url": str(source.get("channel_url") or ""),
        "last_warmed_at": str(source.get("last_warmed_at") or ""),
        "has_password": bool(source.get("account_password")),
        "has_2fa": bool(source.get("account_2fa_secret")),
    }
