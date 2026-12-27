from __future__ import annotations

import io
import json
import os
import re
import shutil
import struct
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

_MODULE_FILE = Path(__file__).resolve()
_PROJECT_ROOT = _MODULE_FILE.parents[2] if _MODULE_FILE.parent.name == "core" else _MODULE_FILE.parent
DEFAULT_EXTENSIONS_ROOT = _PROJECT_ROOT / "extensions"
VALID_ASSIGN_MODES = ("add", "replace", "remove")

_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9_-]+")
_CWS_ID_RE = re.compile(r"(?<![a-p])([a-p]{32})(?![a-p])")
_CWS_DOWNLOAD_URL = (
    "https://clients2.google.com/service/update2/crx"
    "?response=redirect&prodversion=146.0.0.0&acceptformat=crx2,crx3"
    "&x=id%3D{ext_id}%26uc"
)


@dataclass
class ExtensionEntry:
    slug: str
    name: str
    version: str
    description: str
    path: str
    valid: bool
    error: str = ""

    @property
    def id(self) -> str:
        return self.slug

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.slug,
            "slug": self.slug,
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "path": self.path,
            "valid": self.valid,
            "error": self.error,
        }


def _normalize_path(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _sanitize_slug(raw: str) -> str:
    cleaned = _SLUG_CLEAN_RE.sub("-", raw.strip().lower()).strip("-_")
    if not cleaned or cleaned in {".", ".."}:
        raise ValueError(f"Invalid extension slug: {raw!r}")
    return cleaned


def _resolve_i18n_text(value: str, ext_dir: Path, default_locale: str) -> str:
    if not value.startswith("__MSG_") or not value.endswith("__"):
        return value
    msg_key = value[6:-2].strip()
    if not msg_key:
        return value
    locales_dir = ext_dir / "_locales"
    if not locales_dir.is_dir():
        return value
    candidates = [loc for loc in (default_locale, "en", "en_US", "vi") if loc]
    for loc in candidates:
        msg_file = locales_dir / loc / "messages.json"
        if msg_file.is_file():
            try:
                msgs = json.loads(msg_file.read_text(encoding="utf-8-sig"))
                if isinstance(msgs, dict):
                    entry = msgs.get(msg_key) or next(
                        (v for k, v in msgs.items() if k.lower() == msg_key.lower()),
                        None,
                    )
                    if isinstance(entry, dict) and entry.get("message"):
                        return str(entry["message"]).strip()
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                pass
    return value


def _read_manifest(ext_dir: Path) -> ExtensionEntry:
    manifest_path = ext_dir / "manifest.json"
    abs_path = os.path.abspath(str(ext_dir))
    slug = ext_dir.name

    try:
        raw_text = manifest_path.read_text(encoding="utf-8-sig")
        data = json.loads(raw_text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return ExtensionEntry(
            slug=slug,
            name=slug,
            version="",
            description="",
            path=abs_path,
            valid=False,
            error=str(exc),
        )

    if not isinstance(data, dict):
        return ExtensionEntry(
            slug=slug,
            name=slug,
            version="",
            description="",
            path=abs_path,
            valid=False,
            error="manifest.json must contain a JSON object",
        )

    default_locale = str(data.get("default_locale") or "en").strip()
    name = _resolve_i18n_text(str(data.get("name") or "").strip(), ext_dir, default_locale)
    version = str(data.get("version") or "").strip()
    description = _resolve_i18n_text(str(data.get("description") or "").strip(), ext_dir, default_locale)
    valid = bool(name)
    error = "" if valid else "manifest.json missing required 'name' field"

    return ExtensionEntry(
        slug=slug,
        name=name or slug,
        version=version,
        description=description,
        path=abs_path,
        valid=valid,
        error=error,
    )


def list_extensions(
    extensions_root: str | Path = DEFAULT_EXTENSIONS_ROOT,
) -> list[dict[str, Any]]:
    """Scan *extensions_root* for extension subfolders with manifest.json."""
    root = Path(extensions_root)
    if not root.is_dir():
        return []

    entries: list[ExtensionEntry] = []
    for child in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if not child.is_dir():
            continue
        if child.name.startswith(".") or child.name == "__pycache__":
            continue
        if not (child / "manifest.json").is_file():
            continue
        entries.append(_read_manifest(child))

    entries.sort(key=lambda item: (item.name.lower(), item.slug.lower()))
    return [entry.to_dict() for entry in entries]


def install_extension_folder(
    src_dir: str | Path,
    extensions_root: str | Path = DEFAULT_EXTENSIONS_ROOT,
    slug: str | None = None,
    overwrite: bool = True,
) -> dict[str, Any]:
    """Validate *src_dir* has a valid manifest.json and copy it into *extensions_root*."""
    src_path = Path(src_dir)
    if not src_path.is_dir():
        raise ValueError(f"Extension source folder does not exist: {src_dir}")

    manifest_path = src_path / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError(f"manifest.json not found in {src_dir}")

    probe = _read_manifest(src_path)
    if not probe.valid:
        raise ValueError(f"Invalid manifest.json in {src_dir}: {probe.error}")

    target_slug = _sanitize_slug(slug if slug is not None else src_path.name)
    root = Path(extensions_root)
    root.mkdir(parents=True, exist_ok=True)
    dest_dir = root / target_slug

    if src_path.resolve() != dest_dir.resolve():
        if dest_dir.exists():
            if not overwrite:
                raise FileExistsError(f"Extension '{target_slug}' already exists")
            shutil.rmtree(dest_dir)
        shutil.copytree(src_path, dest_dir)

    return _read_manifest(dest_dir).to_dict()


def remove_extension(
    slug: str,
    extensions_root: str | Path = DEFAULT_EXTENSIONS_ROOT,
) -> bool:
    """Remove an extension folder by *slug* from *extensions_root*."""
    if not slug or "/" in slug or "\\" in slug or slug in {".", ".."}:
        return False

    root = Path(extensions_root)
    if not root.is_dir():
        return False

    target = root / slug
    try:
        if target.resolve().parent != root.resolve():
            return False
    except OSError:
        return False

    if not target.is_dir():
        return False

    shutil.rmtree(target)
    return True


def _dedupe_paths(paths: Iterable[str | Path]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for raw in paths:
        text = str(raw).strip()
        if not text:
            continue
        abs_p = os.path.abspath(text)
        norm_p = os.path.normcase(abs_p)
        if norm_p in seen:
            continue
        seen.add(norm_p)
        result.append(abs_p)
    return result


def bulk_assign_extensions(
    store: Any,
    profile_ids: Iterable[str],
    extension_paths: Iterable[str | Path],
    mode: str = "add",
) -> int:
    """Bulk add, replace, or remove extension paths on profiles in *store*.

    Normalizes paths with ``os.path.normcase(os.path.abspath(...))`` to avoid
    duplicates, updates ``store.profiles`` in place, calls ``store.save()``
    when at least one profile changes, and returns the count of updated profiles.
    """
    if mode not in VALID_ASSIGN_MODES:
        raise ValueError(f"Unsupported mode {mode!r}; expected one of {VALID_ASSIGN_MODES}")

    target_ids = {str(pid) for pid in (profile_ids or []) if pid}
    if not target_ids:
        return 0

    incoming = _dedupe_paths(extension_paths or [])
    incoming_norms = {_normalize_path(p) for p in incoming}

    if mode in ("add", "remove") and not incoming:
        return 0

    updated = 0
    for profile in getattr(store, "profiles", []):
        if profile.get("id") not in target_ids:
            continue

        current_raw = [str(p) for p in (profile.get("extensions") or []) if str(p).strip()]
        current_norms = [_normalize_path(p) for p in current_raw]

        if mode == "add":
            new_list = list(current_raw)
            seen = set(current_norms)
            for abs_p in incoming:
                norm_p = _normalize_path(abs_p)
                if norm_p not in seen:
                    seen.add(norm_p)
                    new_list.append(abs_p)
        elif mode == "replace":
            new_list = list(incoming)
        else:  # remove
            new_list = [
                p for p in current_raw if _normalize_path(p) not in incoming_norms
            ]

        new_norms = [_normalize_path(p) for p in new_list]
        if new_norms != current_norms:
            profile["extensions"] = new_list
            updated += 1

    if updated:
        store.save()

    return updated


def extract_crx_to_zip_bytes(data: bytes) -> bytes:
    """Extract embedded ZIP payload from CRX2/CRX3 bytes (or return raw ZIP bytes)."""
    if not data:
        raise ValueError("File extension rỗng.")
    if data[:4] == b"PK\x03\x04" or data[:4] == b"PK\x05\x06":
        return data
    if data[:4] != b"Cr24":
        raise ValueError("File không phải định dạng .zip hoặc .crx hợp lệ.")
    if len(data) < 12:
        raise ValueError("Header file .crx bị hỏng hoặc quá ngắn.")
    version = struct.unpack("<I", data[4:8])[0]
    if version == 2:
        if len(data) < 16:
            raise ValueError("Header CRX2 bị thiếu dữ liệu.")
        pubkey_len, sig_len = struct.unpack("<II", data[8:16])
        offset = 16 + pubkey_len + sig_len
    elif version == 3:
        header_size = struct.unpack("<I", data[8:12])[0]
        offset = 12 + header_size
    else:
        raise ValueError(f"Không hỗ trợ phiên bản CRX v{version}.")
    if offset >= len(data) or data[offset : offset + 2] != b"PK":
        raise ValueError("Không tìm thấy dữ liệu ZIP bên trong file .crx.")
    return data[offset:]


def _safe_extract_zip(zip_bytes: bytes, dest_dir: Path) -> None:
    dest_resolved = dest_dir.resolve()
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        for member in zf.infolist():
            rel = Path(member.filename)
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError(f"Đường dẫn không an toàn trong file nén: {member.filename}")
            target = (dest_resolved / rel).resolve()
            if target != dest_resolved and dest_resolved not in target.parents:
                raise ValueError(f"Đường dẫn thoát khỏi thư mục đích: {member.filename}")
        zf.extractall(dest_resolved)


def _locate_manifest_dir(root: Path) -> Path:
    if (root / "manifest.json").is_file():
        return root
    candidates = [
        p.parent
        for p in root.rglob("manifest.json")
        if p.is_file() and "__MACOSX" not in p.parts
    ]
    if not candidates:
        raise ValueError("Không tìm thấy manifest.json bên trong gói extension.")
    candidates.sort(key=lambda p: len(p.parts))
    return candidates[0]


def install_extension_archive(
    archive_path: str | Path,
    extensions_root: str | Path = DEFAULT_EXTENSIONS_ROOT,
    slug: str | None = None,
    overwrite: bool = True,
) -> dict[str, Any]:
    """Install an extension from a local .zip or .crx file into *extensions_root*."""
    src = Path(archive_path)
    if not src.is_file():
        raise ValueError(f"Không tìm thấy file extension: {archive_path}")
    raw = src.read_bytes()
    zip_bytes = extract_crx_to_zip_bytes(raw)
    with tempfile.TemporaryDirectory(prefix="cbm-ext-") as tmp_dir:
        tmp_path = Path(tmp_dir)
        _safe_extract_zip(zip_bytes, tmp_path)
        ext_dir = _locate_manifest_dir(tmp_path)
        chosen_slug = slug if slug is not None else src.stem
        return install_extension_folder(
            ext_dir,
            extensions_root=extensions_root,
            slug=chosen_slug,
            overwrite=overwrite,
        )


def parse_chrome_webstore_id(url_or_id: str) -> str:
    """Extract the 32-character Chrome Web Store extension ID from a URL or raw ID."""
    text = (url_or_id or "").strip()
    if not text:
        raise ValueError("Hãy nhập URL Chrome Web Store hoặc Extension ID (32 ký tự).")
    match = _CWS_ID_RE.search(text.lower())
    if not match:
        raise ValueError(
            "Không tìm thấy Extension ID hợp lệ (32 ký tự chữ thường a-p) trong URL/ID."
        )
    return match.group(1)


def install_extension_from_webstore(
    url_or_id: str,
    extensions_root: str | Path = DEFAULT_EXTENSIONS_ROOT,
    slug: str | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Download a .crx extension from Chrome Web Store and install it into *extensions_root*."""
    import httpx

    ext_id = parse_chrome_webstore_id(url_or_id)
    url = _CWS_DOWNLOAD_URL.format(ext_id=ext_id)
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36"
        )
    }
    with httpx.Client(follow_redirects=True, timeout=timeout) as client:
        response = client.get(url, headers=headers)
    if response.status_code == 204 or response.status_code == 404:
        raise RuntimeError(
            f"Chrome Web Store không trả về gói cài đặt cho ID '{ext_id}' (HTTP {response.status_code})."
        )
    if response.status_code >= 400:
        raise RuntimeError(
            f"Tải từ Chrome Web Store thất bại (HTTP {response.status_code})."
        )
    data = response.content
    if not data:
        raise RuntimeError("Chrome Web Store trả về file rỗng.")
    zip_bytes = extract_crx_to_zip_bytes(data)
    with tempfile.TemporaryDirectory(prefix="cbm-cws-") as tmp_dir:
        tmp_path = Path(tmp_dir)
        _safe_extract_zip(zip_bytes, tmp_path)
        ext_dir = _locate_manifest_dir(tmp_path)
        return install_extension_folder(
            ext_dir,
            extensions_root=extensions_root,
            slug=slug or ext_id,
            overwrite=True,
        )
