"""Telegram Bot & Webhook Notification Engine for DuzkBrowser."""

from __future__ import annotations

from contextlib import suppress
from datetime import datetime
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any
import urllib.error
import urllib.request

import manager_core as core


DEFAULT_NOTIFICATION_CONFIG: dict[str, Any] = {
    "enabled": False,
    "telegram_enabled": False,
    "telegram_bot_token": "",
    "telegram_chat_id": "",
    "webhook_enabled": False,
    "webhook_url": "",
    "notify_on_warmup": True,
    "notify_on_checkpoint": True,
    "notify_on_schedule": True,
    "notify_on_campaign": True,
    "notify_on_publish": True,
    "updated_at": "",
}

_EVENT_FLAG_MAP: dict[str, str] = {
    "warmup": "notify_on_warmup",
    "checkpoint": "notify_on_checkpoint",
    "schedule": "notify_on_schedule",
    "campaign": "notify_on_campaign",
    "publish": "notify_on_publish",
}


def _safe_protect(val: str) -> str:
    text = str(val or "").strip()
    if not text:
        return ""
    if text.startswith("AQAAANCMnd8"):
        return text
    try:
        return core.protect_secret(text)
    except Exception:
        return text


def _safe_unprotect(val: str) -> str:
    text = str(val or "").strip()
    if not text:
        return ""
    try:
        return core.unprotect_secret(text)
    except Exception:
        return text


class NotificationConfigStore:
    """Stores Telegram/Webhook notification settings in data/notification_config.json."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else (core.DATA_ROOT / "notification_config.json")
        self._lock = threading.RLock()

    def load(self, *, decrypt: bool = True) -> dict[str, Any]:
        cfg = dict(DEFAULT_NOTIFICATION_CONFIG)
        with self._lock:
            if self.path.exists():
                with suppress(Exception):
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        cfg.update(raw)
        if decrypt:
            cfg["telegram_bot_token"] = _safe_unprotect(str(cfg.get("telegram_bot_token") or ""))
            cfg["webhook_url"] = _safe_unprotect(str(cfg.get("webhook_url") or ""))
        return cfg

    def save(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            current = self.load(decrypt=True)
            for key in DEFAULT_NOTIFICATION_CONFIG:
                if key in patch:
                    if key in (
                        "enabled",
                        "telegram_enabled",
                        "webhook_enabled",
                        "notify_on_warmup",
                        "notify_on_checkpoint",
                        "notify_on_schedule",
                        "notify_on_campaign",
                        "notify_on_publish",
                    ):
                        current[key] = bool(patch[key])
                    else:
                        current[key] = str(patch[key] or "").strip()
            current["updated_at"] = datetime.now().isoformat(timespec="seconds")

            to_disk = dict(current)
            to_disk["telegram_bot_token"] = _safe_protect(current["telegram_bot_token"])
            to_disk["webhook_url"] = _safe_protect(current["webhook_url"])

            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix=".notify-", suffix=".tmp", dir=str(self.path.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(to_disk, fh, ensure_ascii=False, indent=2)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp_name, self.path)
            except Exception:
                with suppress(OSError):
                    os.unlink(tmp_name)
                raise
            return current


def _post_json(url: str, payload: dict[str, Any], timeout: float = 8.0) -> tuple[bool, str]:
    clean_url = str(url or "").strip()
    if not clean_url.lower().startswith(("http://", "https://")):
        return False, "URL không hợp lệ (cần http:// hoặc https://)."
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        clean_url,
        data=data,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "DuzkBrowser/7.1",
        },
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            code = getattr(resp, "status", 200)
            return (200 <= int(code) < 300), f"HTTP {code}"
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code}"
    except Exception as exc:
        return False, str(exc)


def send_telegram(bot_token: str, chat_id: str, text: str, *, timeout: float = 8.0) -> tuple[bool, str]:
    token = str(bot_token or "").strip()
    cid = str(chat_id or "").strip()
    if not token or not cid:
        return False, "Thiếu Telegram Bot Token hoặc Chat ID."
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    return _post_json(
        url,
        {
            "chat_id": cid,
            "text": str(text or "")[:3900],
            "disable_web_page_preview": True,
        },
        timeout=timeout,
    )


def send_webhook(
    webhook_url: str,
    *,
    event: str,
    title: str,
    message: str,
    level: str = "info",
    details: dict[str, Any] | None = None,
    timeout: float = 8.0,
) -> tuple[bool, str]:
    url = str(webhook_url or "").strip()
    if not url:
        return False, "Thiếu Webhook URL."
    formatted = f"[{level.upper()}] {title}\n{message}".strip()
    payload: dict[str, Any] = {
        "app": "DuzkBrowser",
        "event": str(event or "general"),
        "level": str(level or "info"),
        "title": str(title or ""),
        "message": str(message or ""),
        # Compatibility keys for Discord (content) & Slack (text) webhooks
        "content": formatted[:1950],
        "text": formatted[:3900],
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "details": details or {},
    }
    return _post_json(url, payload, timeout=timeout)


def notify_event(
    event: str,
    title: str,
    message: str,
    *,
    level: str = "info",
    details: dict[str, Any] | None = None,
    config_store: NotificationConfigStore | None = None,
    force: bool = False,
    timeout: float = 8.0,
) -> dict[str, Any]:
    """Dispatch notification via configured Telegram and/or Webhook channels."""
    store = config_store or NotificationConfigStore()
    cfg = store.load(decrypt=True)
    if not force:
        if not cfg.get("enabled"):
            return {"ok": True, "skipped": True, "reason": "disabled", "channels": {}}
        flag = _EVENT_FLAG_MAP.get(str(event or "").strip().lower())
        if flag and not cfg.get(flag, True):
            return {"ok": True, "skipped": True, "reason": f"{flag}=false", "channels": {}}

    icon = {"error": "🚨", "warning": "⚠️", "success": "✅"}.get(str(level).lower(), "📣")
    text_body = f"{icon} DuzkBrowser · {title}\n{message}".strip()
    channels: dict[str, dict[str, Any]] = {}
    any_attempted = False
    any_ok = False

    if cfg.get("telegram_enabled") and cfg.get("telegram_bot_token") and cfg.get("telegram_chat_id"):
        any_attempted = True
        ok, info = send_telegram(cfg["telegram_bot_token"], cfg["telegram_chat_id"], text_body, timeout=timeout)
        channels["telegram"] = {"ok": ok, "detail": info}
        if ok:
            any_ok = True

    if cfg.get("webhook_enabled") and cfg.get("webhook_url"):
        any_attempted = True
        ok, info = send_webhook(
            cfg["webhook_url"],
            event=event,
            title=title,
            message=message,
            level=level,
            details=details,
            timeout=timeout,
        )
        channels["webhook"] = {"ok": ok, "detail": info}
        if ok:
            any_ok = True

    if not any_attempted:
        return {"ok": False, "skipped": True, "reason": "no_channel_configured", "channels": channels}

    return {"ok": any_ok, "skipped": False, "channels": channels}
