from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import struct
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import manager_core as core


TEAM_DB = core.DATA_ROOT / "team.db"
MAX_FAILED_ATTEMPTS = 5
LOCK_MINUTES = 10

ROLE_LABELS = {
    "admin": "Quản trị viên",
    "manager": "Quản lý",
    "operator": "Nhân viên vận hành",
    "viewer": "Chỉ xem",
}

PERMISSIONS = {
    "admin": {
        "profile.view",
        "profile.open",
        "profile.create",
        "profile.edit",
        "profile.clone",
        "profile.delete",
        "profile.backup",
        "profile.pin",
        "profile.folder",
        "proxy.manage",
        "browser.update",
        "trash.manage",
        "snapshot.manage",
        "audit.view",
        "users.manage",
    },
    "manager": {
        "profile.view",
        "profile.open",
        "profile.create",
        "profile.edit",
        "profile.clone",
        "profile.delete",
        "profile.backup",
        "profile.pin",
        "profile.folder",
        "proxy.manage",
        "trash.manage",
        "snapshot.manage",
        "audit.view",
    },
    "operator": {
        "profile.view",
        "profile.open",
    },
    "viewer": {
        "profile.view",
    },
}


class AuthError(RuntimeError):
    pass


class NeedsTOTP(AuthError):
    pass


def validate_username(username: str) -> str:
    value = username.strip().lower()
    if len(value) < 3 or len(value) > 40:
        raise ValueError("Tên đăng nhập phải có 3–40 ký tự.")
    if not all(char.isalnum() or char in "._-" for char in value):
        raise ValueError("Tên đăng nhập chỉ dùng chữ, số, dấu chấm, gạch ngang hoặc gạch dưới.")
    return value


def validate_password(password: str) -> None:
    if len(password) < 10:
        raise ValueError("Mật khẩu phải có ít nhất 10 ký tự.")
    if not any(char.islower() for char in password):
        raise ValueError("Mật khẩu cần ít nhất một chữ thường.")
    if not any(char.isupper() for char in password):
        raise ValueError("Mật khẩu cần ít nhất một chữ hoa.")
    if not any(char.isdigit() for char in password):
        raise ValueError("Mật khẩu cần ít nhất một chữ số.")


def hash_password(password: str) -> str:
    validate_password(password)
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32
    )
    return (
        "scrypt$"
        + base64.b64encode(salt).decode("ascii")
        + "$"
        + base64.b64encode(digest).decode("ascii")
    )


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, salt_value, digest_value = encoded.split("$", 2)
        if algorithm != "scrypt":
            return False
        salt = base64.b64decode(salt_value)
        expected = base64.b64decode(digest_value)
        actual = hashlib.scrypt(
            password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=len(expected)
        )
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def generate_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _decode_totp_secret(secret: str) -> bytes:
    cleaned = "".join(ch for ch in str(secret or "") if not ch.isspace() and ch != "-").upper()
    padding = "=" * ((8 - len(cleaned) % 8) % 8)
    return base64.b32decode(cleaned + padding)


def totp_code(secret: str, timestamp: float | None = None, step: int = 30) -> str:
    counter = int((timestamp if timestamp is not None else time.time()) // step)
    digest = hmac.new(
        _decode_totp_secret(secret),
        struct.pack(">Q", counter),
        hashlib.sha1,
    ).digest()
    offset = digest[-1] & 0x0F
    number = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{number:06d}"


def verify_totp(secret: str, code: str, timestamp: float | None = None) -> bool:
    if not code.isdigit() or len(code) != 6:
        return False
    now = timestamp if timestamp is not None else time.time()
    return any(
        hmac.compare_digest(totp_code(secret, now + offset * 30), code)
        for offset in (-1, 0, 1)
    )


def generate_recovery_codes(count: int = 10) -> list[str]:
    codes = []
    for _index in range(count):
        value = base64.b32encode(secrets.token_bytes(8)).decode("ascii").rstrip("=")
        codes.append(f"{value[:4]}-{value[4:8]}-{value[8:12]}")
    return codes


def recovery_code_hash(code: str) -> str:
    normalized = "".join(char for char in code.upper() if char.isalnum())
    return hashlib.sha256(normalized.encode("ascii", errors="ignore")).hexdigest()


def totp_uri(secret: str, username: str) -> str:
    issuer = "DuzkBrowser Manager Internal"
    return (
        f"otpauth://totp/{quote(issuer)}:{quote(username)}"
        f"?secret={secret}&issuer={quote(issuer)}&digits=6&period=30"
    )


class TeamStore:
    def __init__(self, path: Path = TEAM_DB):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @contextmanager
    def connection(self):
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def _init_db(self) -> None:
        with self.connection() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    display_name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL,
                    totp_secret TEXT NOT NULL DEFAULT '',
                    totp_enabled INTEGER NOT NULL DEFAULT 0,
                    recovery_codes TEXT NOT NULL DEFAULT '[]',
                    must_change_password INTEGER NOT NULL DEFAULT 0,
                    active INTEGER NOT NULL DEFAULT 1,
                    failed_attempts INTEGER NOT NULL DEFAULT 0,
                    locked_until TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    last_login TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS assignments (
                    user_id TEXT NOT NULL,
                    profile_id TEXT NOT NULL,
                    PRIMARY KEY (user_id, profile_id),
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                );
                """
            )
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(users)").fetchall()
            }
            if "recovery_codes" not in columns:
                connection.execute(
                    "ALTER TABLE users ADD COLUMN recovery_codes TEXT NOT NULL DEFAULT '[]'"
                )
            if "must_change_password" not in columns:
                connection.execute(
                    "ALTER TABLE users ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 0"
                )

    def has_users(self) -> bool:
        with self.connection() as connection:
            return connection.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None

    def create_user(
        self,
        *,
        username: str,
        display_name: str,
        password: str,
        role: str,
        totp_secret: str = "",
        totp_enabled: bool = False,
        recovery_codes: list[str] | None = None,
        must_change_password: bool = False,
    ) -> dict:
        username = validate_username(username)
        display_name = display_name.strip()
        if not display_name:
            raise ValueError("Hãy nhập tên hiển thị.")
        if role not in ROLE_LABELS:
            raise ValueError("Vai trò không hợp lệ.")
        if role == "admin" and not totp_enabled:
            raise ValueError("Quản trị viên bắt buộc bật 2FA.")
        if role == "admin" and not recovery_codes:
            raise ValueError("Quản trị viên bắt buộc có mã khôi phục 2FA.")
        password_hash = hash_password(password)
        protected_totp = core.protect_secret(totp_secret) if totp_secret else ""
        recovery_hashes = [recovery_code_hash(code) for code in (recovery_codes or [])]
        user_id = str(uuid.uuid4())
        try:
            with self.connection() as connection:
                connection.execute(
                    """
                    INSERT INTO users (
                        id, username, display_name, password_hash, role,
                        totp_secret, totp_enabled, recovery_codes,
                        must_change_password, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        username,
                        display_name,
                        password_hash,
                        role,
                        protected_totp,
                        1 if totp_enabled else 0,
                        json.dumps(recovery_hashes),
                        1 if must_change_password else 0,
                        datetime.now().isoformat(timespec="seconds"),
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise ValueError("Tên đăng nhập đã tồn tại.") from exc
        return self.get_user(user_id)

    def get_user(self, user_id: str) -> dict | None:
        with self.connection() as connection:
            row = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return dict(row) if row else None

    def get_by_username(self, username: str) -> dict | None:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT * FROM users WHERE username = ? COLLATE NOCASE",
                (username.strip(),),
            ).fetchone()
        return dict(row) if row else None

    def list_users(self) -> list[dict]:
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT * FROM users ORDER BY CASE role WHEN 'admin' THEN 0 WHEN 'manager' THEN 1 ELSE 2 END, display_name"
            ).fetchall()
        return [dict(row) for row in rows]

    def _record_failure(self, user: dict) -> None:
        attempts = int(user.get("failed_attempts", 0)) + 1
        locked_until = ""
        if attempts >= MAX_FAILED_ATTEMPTS:
            attempts = 0
            locked_until = (datetime.now() + timedelta(minutes=LOCK_MINUTES)).isoformat(
                timespec="seconds"
            )
        with self.connection() as connection:
            connection.execute(
                "UPDATE users SET failed_attempts = ?, locked_until = ? WHERE id = ?",
                (attempts, locked_until, user["id"]),
            )

    def authenticate(self, username: str, password: str, code: str = "") -> dict:
        user = self.get_by_username(username)
        generic_error = "Tên đăng nhập hoặc mật khẩu không đúng."
        if not user or not user.get("active"):
            raise AuthError(generic_error)
        locked_until = user.get("locked_until", "")
        if locked_until:
            try:
                until = datetime.fromisoformat(locked_until)
                if until > datetime.now():
                    remaining = max(1, int((until - datetime.now()).total_seconds() // 60) + 1)
                    raise AuthError(f"Tài khoản đang tạm khóa. Thử lại sau {remaining} phút.")
            except ValueError:
                pass
        if not verify_password(password, user["password_hash"]):
            self._record_failure(user)
            raise AuthError(generic_error)
        if user.get("totp_enabled"):
            if not code:
                raise NeedsTOTP("Cần mã 2FA.")
            try:
                secret = core.unprotect_secret(user.get("totp_secret", ""))
            except Exception as exc:
                raise AuthError("Không thể đọc khóa 2FA của tài khoản.") from exc
            valid_totp = verify_totp(secret, code)
            used_recovery_code = False
            if not valid_totp:
                used_recovery_code = self.consume_recovery_code(user["id"], code)
            if not valid_totp and not used_recovery_code:
                self._record_failure(user)
                raise AuthError("Mã 2FA hoặc mã khôi phục không đúng.")
            user["used_recovery_code"] = used_recovery_code
        now = datetime.now().isoformat(timespec="seconds")
        with self.connection() as connection:
            connection.execute(
                "UPDATE users SET failed_attempts = 0, locked_until = '', last_login = ? WHERE id = ?",
                (now, user["id"]),
            )
        user["last_login"] = now
        user["failed_attempts"] = 0
        user["locked_until"] = ""
        return user

    def set_active(self, user_id: str, active: bool) -> None:
        with self.connection() as connection:
            connection.execute(
                "UPDATE users SET active = ? WHERE id = ?",
                (1 if active else 0, user_id),
            )

    def update_role(self, user_id: str, role: str) -> None:
        if role not in ROLE_LABELS:
            raise ValueError("Vai trò không hợp lệ.")
        user = self.get_user(user_id)
        if not user:
            raise ValueError("Không tìm thấy người dùng.")
        if role == "admin" and not user.get("totp_enabled"):
            raise ValueError("Phải bật 2FA trước khi nâng lên quản trị viên.")
        with self.connection() as connection:
            connection.execute("UPDATE users SET role = ? WHERE id = ?", (role, user_id))

    def reset_password(self, user_id: str, password: str) -> None:
        encoded = hash_password(password)
        with self.connection() as connection:
            connection.execute(
                """
                UPDATE users
                SET password_hash = ?, failed_attempts = 0, locked_until = '',
                    must_change_password = 1
                WHERE id = ?
                """,
                (encoded, user_id),
            )

    def change_password(self, user_id: str, current_password: str, new_password: str) -> None:
        user = self.get_user(user_id)
        if not user or not verify_password(current_password, user["password_hash"]):
            raise ValueError("Mật khẩu hiện tại không đúng.")
        encoded = hash_password(new_password)
        with self.connection() as connection:
            connection.execute(
                """
                UPDATE users
                SET password_hash = ?, must_change_password = 0,
                    failed_attempts = 0, locked_until = ''
                WHERE id = ?
                """,
                (encoded, user_id),
            )

    def enable_totp(
        self,
        user_id: str,
        secret: str,
        recovery_codes: list[str] | None = None,
    ) -> None:
        protected = core.protect_secret(secret)
        codes = recovery_codes or generate_recovery_codes()
        encoded_codes = json.dumps([recovery_code_hash(code) for code in codes])
        with self.connection() as connection:
            connection.execute(
                """
                UPDATE users
                SET totp_secret = ?, totp_enabled = 1, recovery_codes = ?
                WHERE id = ?
                """,
                (protected, encoded_codes, user_id),
            )

    def disable_totp(self, user_id: str) -> None:
        user = self.get_user(user_id)
        if user and user.get("role") == "admin":
            raise ValueError("Không thể tắt 2FA của quản trị viên.")
        with self.connection() as connection:
            connection.execute(
                """
                UPDATE users
                SET totp_secret = '', totp_enabled = 0, recovery_codes = '[]'
                WHERE id = ?
                """,
                (user_id,),
            )

    def replace_recovery_codes(self, user_id: str, codes: list[str]) -> None:
        encoded = json.dumps([recovery_code_hash(code) for code in codes])
        with self.connection() as connection:
            connection.execute(
                "UPDATE users SET recovery_codes = ? WHERE id = ?",
                (encoded, user_id),
            )

    def consume_recovery_code(self, user_id: str, code: str) -> bool:
        candidate = recovery_code_hash(code)
        with self.connection() as connection:
            row = connection.execute(
                "SELECT recovery_codes FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            if not row:
                return False
            try:
                codes = list(json.loads(row["recovery_codes"] or "[]"))
            except (TypeError, ValueError):
                codes = []
            match = next(
                (stored for stored in codes if hmac.compare_digest(stored, candidate)),
                None,
            )
            if not match:
                return False
            codes.remove(match)
            connection.execute(
                "UPDATE users SET recovery_codes = ? WHERE id = ?",
                (json.dumps(codes), user_id),
            )
            return True

    def recovery_code_count(self, user_id: str) -> int:
        user = self.get_user(user_id)
        if not user:
            return 0
        try:
            return len(json.loads(user.get("recovery_codes") or "[]"))
        except (TypeError, ValueError):
            return 0

    def permissions(self, user: dict) -> set[str]:
        return set(PERMISSIONS.get(user.get("role", ""), set()))

    def can(self, user: dict, permission: str) -> bool:
        return permission in self.permissions(user)

    def assigned_profile_ids(self, user: dict) -> set[str] | None:
        if user.get("role") in {"admin", "manager"}:
            return None
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT profile_id FROM assignments WHERE user_id = ?",
                (user["id"],),
            ).fetchall()
        return {row["profile_id"] for row in rows}

    def set_assignments(self, user_id: str, profile_ids: list[str]) -> None:
        with self.connection() as connection:
            connection.execute("DELETE FROM assignments WHERE user_id = ?", (user_id,))
            connection.executemany(
                "INSERT INTO assignments (user_id, profile_id) VALUES (?, ?)",
                [(user_id, profile_id) for profile_id in sorted(set(profile_ids))],
            )

    def assignments_for(self, user_id: str) -> set[str]:
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT profile_id FROM assignments WHERE user_id = ?",
                (user_id,),
            ).fetchall()
        return {row["profile_id"] for row in rows}

    def admin_count(self) -> int:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS count FROM users WHERE role = 'admin' AND active = 1"
            ).fetchone()
        return int(row["count"])
