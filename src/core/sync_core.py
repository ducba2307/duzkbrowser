"""End-to-End Encrypted Cloud/Folder Sync for DuzkBrowser."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import secrets
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

SYNC_MAGIC = b"CBMSYNC1"
SYNC_SALT_LEN = 16
SYNC_NONCE_LEN = 12
DEFAULT_BUNDLE_NAME = "duzkbrowser-sync.cbmsync"


# Applies to new bundles only; older bundles with shorter passphrases can still be opened.
MIN_PASSPHRASE_LEN = 10


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".sync-", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        tmp_path.replace(path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _atomic_write_json(path: Path, payload: Any) -> None:
    raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    _atomic_write_bytes(path, raw)


def load_sync_config(data_root: Path) -> dict[str, Any]:
    cfg_path = Path(data_root) / "sync-config.json"
    default_cfg = {
        "sync_folder": "",
        "bundle_name": DEFAULT_BUNDLE_NAME,
        "last_pushed_at": "",
        "last_pulled_at": "",
    }
    if not cfg_path.is_file():
        return default_cfg
    try:
        loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            default_cfg.update(loaded)
    except (OSError, json.JSONDecodeError):
        pass
    return default_cfg


def save_sync_config(data_root: Path, cfg: dict[str, Any]) -> dict[str, Any]:
    clean = {
        "sync_folder": str(cfg.get("sync_folder") or "").strip(),
        "bundle_name": str(cfg.get("bundle_name") or DEFAULT_BUNDLE_NAME).strip() or DEFAULT_BUNDLE_NAME,
        "last_pushed_at": str(cfg.get("last_pushed_at") or ""),
        "last_pulled_at": str(cfg.get("last_pulled_at") or ""),
    }
    _atomic_write_json(Path(data_root) / "sync-config.json", clean)
    return clean


def _read_json_safe(path: Path, default: Any) -> Any:
    if not path.is_file():
        return copy.deepcopy(default)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return copy.deepcopy(default)


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

    kdf = Scrypt(salt=salt, length=32, n=2**15, r=8, p=1)
    return kdf.derive(passphrase.encode("utf-8"))


def _decrypt_profile_secrets(profiles: list[dict], decrypt_fn: Callable[[str], str] | None) -> list[dict]:
    dec = decrypt_fn or (lambda v: v)
    out: list[dict] = []
    for prof in profiles:
        item = copy.deepcopy(prof)
        for field in ("proxy_password", "account_password", "account_2fa_secret"):
            val = str(item.get(field) or "")
            if val:
                item[field] = dec(val)
        out.append(item)
    return out


def _encrypt_profile_secrets(profiles: list[dict], encrypt_fn: Callable[[str], str] | None) -> list[dict]:
    enc = encrypt_fn or (lambda v: v)
    out: list[dict] = []
    for prof in profiles:
        item = copy.deepcopy(prof)
        for field in ("proxy_password", "account_password", "account_2fa_secret"):
            val = str(item.get(field) or "")
            if val:
                item[field] = enc(val)
        out.append(item)
    return out


def recover_legacy_proxy_secrets(
    incoming: list[dict], current: list[dict]
) -> tuple[list[dict], int]:
    """Handle bundles whose proxy passwords are still the source machine's ciphertext.

    Keeps this machine's own password for the same proxy id, else clears it.
    Returns the proxies and how many passwords must be typed again.
    """
    local = {p.get("id"): str(p.get("proxy_password") or "") for p in current if p.get("id")}
    out: list[dict] = []
    missing = 0
    for proxy in incoming:
        item = copy.deepcopy(proxy)
        if item.get("proxy_password"):
            item["proxy_password"] = local.get(item.get("id"), "")
            missing += not item["proxy_password"]
        out.append(item)
    return out, missing


def _decrypt_proxy_secrets(proxies: list[dict], decrypt_fn: Callable[[str], str] | None) -> list[dict]:
    dec = decrypt_fn or (lambda v: v)
    out: list[dict] = []
    for proxy in proxies:
        item = copy.deepcopy(proxy)
        val = str(item.get("proxy_password") or "")
        if val:
            item["proxy_password"] = dec(val)
        out.append(item)
    return out


def _encrypt_proxy_secrets(proxies: list[dict], encrypt_fn: Callable[[str], str] | None) -> list[dict]:
    enc = encrypt_fn or (lambda v: v)
    out: list[dict] = []
    for proxy in proxies:
        item = copy.deepcopy(proxy)
        val = str(item.get("proxy_password") or "")
        if val:
            item["proxy_password"] = enc(val)
        out.append(item)
    return out


def export_e2e_sync_bundle(
    output_path: str | Path,
    passphrase: str,
    *,
    data_root: str | Path,
    decrypt_fn: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Export workspace configs & secrets into an AES-256-GCM E2E encrypted sync bundle."""
    if not passphrase or len(passphrase) < MIN_PASSPHRASE_LEN:
        raise ValueError(f"Mật khẩu đồng bộ E2E phải có ít nhất {MIN_PASSPHRASE_LEN} ký tự.")

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    root = Path(data_root)
    profiles_raw = _read_json_safe(root / "profiles.json", {"profiles": []})
    proxies_raw = _read_json_safe(root / "proxies.json", {"proxies": []})
    workflows_raw = _read_json_safe(root / "workflows.json", {"workflows": []})
    content_raw = _read_json_safe(root / "contents.json", {"contents": []})
    affiliate_raw = _read_json_safe(root / "affiliate_links.json", {"links": []})
    bookmarks_raw = _read_json_safe(root / "default-bookmarks.json", [])

    profiles = _decrypt_profile_secrets(list(profiles_raw.get("profiles") or []), decrypt_fn)
    proxies = _decrypt_proxy_secrets(list(proxies_raw.get("proxies") or []), decrypt_fn)
    workflows = list(workflows_raw.get("workflows") or [])
    contents = list(content_raw.get("contents") or [])
    links = list(affiliate_raw.get("links") or [])

    envelope = {
        "schema": 1,
        "proxy_secrets": "plain",
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "profiles": profiles,
        "proxies": proxies,
        "workflows": workflows,
        "contents": contents,
        "links": links,
        "default_bookmarks": bookmarks_raw if isinstance(bookmarks_raw, list) else [],
    }
    plaintext = json.dumps(envelope, ensure_ascii=False).encode("utf-8")

    salt = secrets.token_bytes(SYNC_SALT_LEN)
    nonce = secrets.token_bytes(SYNC_NONCE_LEN)
    key = _derive_key(passphrase, salt)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, SYNC_MAGIC)
    blob = SYNC_MAGIC + salt + nonce + ciphertext

    target = Path(output_path)
    _atomic_write_bytes(target, blob)
    digest = hashlib.sha256(blob).hexdigest()

    return {
        "path": str(target),
        "sha256": digest,
        "profiles": len(profiles),
        "proxies": len(proxies),
        "workflows": len(workflows),
        "contents": len(contents),
        "links": len(links),
        "exported_at": envelope["exported_at"],
    }


def _merge_by_id(existing: list[dict], incoming: list[dict], key: str = "id") -> list[dict]:
    merged = [copy.deepcopy(item) for item in existing]
    idx_by_id = {item.get(key): i for i, item in enumerate(merged) if item.get(key)}
    for item in incoming:
        item_id = item.get(key)
        if item_id and item_id in idx_by_id:
            merged[idx_by_id[item_id]] = copy.deepcopy(item)
        else:
            merged.append(copy.deepcopy(item))
            if item_id:
                idx_by_id[item_id] = len(merged) - 1
    return merged


def import_e2e_sync_bundle(
    bundle_path: str | Path,
    passphrase: str,
    *,
    data_root: str | Path,
    encrypt_fn: Callable[[str], str] | None = None,
    mode: str = "merge",
) -> dict[str, Any]:
    """Decrypt an E2E sync bundle and merge or replace workspace data with local DPAPI encryption."""
    if not passphrase:
        raise ValueError("Hãy nhập mật khẩu giải mã đồng bộ.")
    if mode not in ("merge", "replace"):
        raise ValueError("Chế độ đồng bộ phải là 'merge' hoặc 'replace'.")

    src = Path(bundle_path)
    if not src.is_file():
        raise FileNotFoundError(f"Không tìm thấy file đồng bộ: {bundle_path}")

    blob = src.read_bytes()
    header_len = len(SYNC_MAGIC) + SYNC_SALT_LEN + SYNC_NONCE_LEN
    if len(blob) <= header_len or blob[: len(SYNC_MAGIC)] != SYNC_MAGIC:
        raise ValueError("File đồng bộ không đúng định dạng DuzkBrowser E2E Sync.")

    salt_start = len(SYNC_MAGIC)
    nonce_start = salt_start + SYNC_SALT_LEN
    salt = blob[salt_start:nonce_start]
    nonce = blob[nonce_start : nonce_start + SYNC_NONCE_LEN]
    ciphertext = blob[header_len:]

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    key = _derive_key(passphrase, salt)
    try:
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, SYNC_MAGIC)
    except Exception as exc:
        raise ValueError("Mật khẩu không đúng hoặc file đồng bộ đã bị sửa đổi.") from exc

    envelope = json.loads(plaintext.decode("utf-8"))
    if not isinstance(envelope, dict) or envelope.get("schema") != 1:
        raise ValueError("Phiên bản gói đồng bộ không được hỗ trợ.")

    root = Path(data_root)
    root.mkdir(parents=True, exist_ok=True)

    inc_profiles = _encrypt_profile_secrets(list(envelope.get("profiles") or []), encrypt_fn)
    proxies_missing_password = 0
    if envelope.get("proxy_secrets") == "plain":
        inc_proxies = _encrypt_proxy_secrets(list(envelope.get("proxies") or []), encrypt_fn)
    else:
        inc_proxies, proxies_missing_password = recover_legacy_proxy_secrets(
            list(envelope.get("proxies") or []),
            list(_read_json_safe(root / "proxies.json", {"proxies": []}).get("proxies") or []),
        )
    inc_workflows = list(envelope.get("workflows") or [])
    inc_contents = list(envelope.get("contents") or [])
    inc_links = list(envelope.get("links") or [])
    inc_bookmarks = list(envelope.get("default_bookmarks") or [])

    if mode == "replace":
        final_profiles = inc_profiles
        final_proxies = inc_proxies
        final_workflows = inc_workflows
        final_contents = inc_contents
        final_links = inc_links
    else:
        cur_profiles = list(_read_json_safe(root / "profiles.json", {"profiles": []}).get("profiles") or [])
        cur_proxies = list(_read_json_safe(root / "proxies.json", {"proxies": []}).get("proxies") or [])
        cur_workflows = list(_read_json_safe(root / "workflows.json", {"workflows": []}).get("workflows") or [])
        cur_contents = list(_read_json_safe(root / "contents.json", {"contents": []}).get("contents") or [])
        cur_links = list(_read_json_safe(root / "affiliate_links.json", {"links": []}).get("links") or [])

        final_profiles = _merge_by_id(cur_profiles, inc_profiles)
        final_proxies = _merge_by_id(cur_proxies, inc_proxies)
        final_workflows = _merge_by_id(cur_workflows, inc_workflows)
        final_contents = _merge_by_id(cur_contents, inc_contents)
        final_links = _merge_by_id(cur_links, inc_links)

    _atomic_write_json(root / "profiles.json", {"profiles": final_profiles})
    _atomic_write_json(root / "proxies.json", {"proxies": final_proxies})
    _atomic_write_json(root / "workflows.json", {"workflows": final_workflows})
    _atomic_write_json(root / "contents.json", {"contents": final_contents})
    _atomic_write_json(root / "affiliate_links.json", {"links": final_links})
    if inc_bookmarks:
        _atomic_write_json(root / "default-bookmarks.json", inc_bookmarks)

    return {
        "profiles": len(final_profiles),
        "proxies": len(final_proxies),
        "workflows": len(final_workflows),
        "contents": len(final_contents),
        "links": len(final_links),
        "proxies_missing_password": proxies_missing_password,
        "imported_at": datetime.now().isoformat(timespec="seconds"),
    }
