"""Official Meta publishing (Facebook Page, Instagram, Threads) and Muse captions.

Uses only the documented APIs with tokens the account owner granted. Kept free of
imports from the rest of the app so it can be tested on its own.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import secrets
import tempfile
import threading
import time
import uuid
from contextlib import suppress
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

# httpx logs full URLs at INFO level, and the OAuth endpoints take secrets as query params.
logging.getLogger("httpx").setLevel(logging.WARNING)

_META_GRAPH_VER = os.environ.get("DUZK_META_GRAPH_VERSION") or "v27.0"
FACEBOOK_API = f"https://graph.facebook.com/{_META_GRAPH_VER}"
INSTAGRAM_API = f"https://graph.instagram.com/{_META_GRAPH_VER}"
THREADS_API = "https://graph.threads.com/v1.0"
MUSE_API = "https://api.meta.ai/v1"

PLATFORMS: dict[str, str] = {"facebook": "Facebook", "instagram": "Instagram", "threads": "Threads"}
MUSE_MODELS = ("muse-spark-1.3", "muse-ember-1.1", "muse-wonder-1.0")
TEXT_LIMITS = {"facebook": 63206, "instagram": 2200, "threads": 500}
THREADS_MAX_LINKS = 5
AFFILIATE_DISCLOSURE = "(Bài viết có liên kết tiếp thị, mình có thể nhận hoa hồng.)"

MISSED_AFTER = timedelta(hours=6)
REFRESH_EVERY = timedelta(days=7)

STATUS_LABELS = {
    "scheduled": "Chờ đăng",
    "publishing": "Đang đăng",
    "published": "Đã đăng",
    "failed": "Lỗi",
    "uncertain": "Cần kiểm tra",
    "missed": "Quá giờ",
}


class SocialError(Exception):
    """A readable failure. ``uncertain`` means the post may already be live."""

    def __init__(self, message: str, *, uncertain: bool = False) -> None:
        super().__init__(message)
        self.uncertain = uncertain


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def text_length(platform: str, text: str) -> int:
    """Threads counts emoji by UTF-8 bytes; the other platforms count characters."""
    if platform != "threads":
        return len(text)
    return sum(len(ch.encode("utf-8")) if ord(ch) >= 0x2600 else 1 for ch in text)


def is_public_https(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and "." in host and not host.startswith("127.")


def compose_text(caption: str, affiliate_url: str = "") -> str:
    """Append the affiliate link together with its disclosure."""
    parts = [caption.strip()]
    if affiliate_url:
        if affiliate_url not in caption:
            parts.append(affiliate_url)
        if AFFILIATE_DISCLOSURE not in caption:
            parts.append(AFFILIATE_DISCLOSURE)
    return "\n\n".join(part for part in parts if part)


def validate_post(platform: str, text: str, media_url: str = "", media_type: str = "", *, has_file: bool = False) -> None:
    """``has_file`` means a local file will get its public link when the post is sent."""
    if platform not in PLATFORMS:
        raise SocialError(f"Nền tảng không hỗ trợ: {platform}")
    label = PLATFORMS[platform]
    if media_url and not is_public_https(media_url):
        raise SocialError("Link ảnh/video phải là địa chỉ https:// công khai; Meta tự tải file từ link này.")
    if (media_url or has_file) and media_type not in ("image", "video"):
        raise SocialError("Hãy chọn loại media: ảnh hoặc video.")
    if platform == "instagram" and not (media_url or has_file):
        raise SocialError("Instagram bắt buộc có ảnh JPEG hoặc video.")
    if not text.strip() and not (media_url or has_file):
        raise SocialError("Bài đăng chưa có nội dung.")
    length, limit = text_length(platform, text), TEXT_LIMITS[platform]
    if length > limit:
        raise SocialError(f"{label} cho tối đa {limit} ký tự, bài này có {length}.")
    if platform == "threads" and len(set(re.findall(r"https?://\S+", text))) > THREADS_MAX_LINKS:
        raise SocialError(f"Threads cho tối đa {THREADS_MAX_LINKS} link trong một bài.")


def write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.stem}_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception:
        with suppress(OSError):
            os.unlink(tmp)
        raise


class ApiClient:
    """JSON over HTTP with readable errors. ``http`` and ``sleep`` are injectable for tests."""

    service = "Meta"

    def __init__(self, http: Any = None, sleep: Callable[[float], Any] = time.sleep) -> None:
        self._http = http or httpx.Client(timeout=httpx.Timeout(60.0, connect=15.0))
        self._sleep = sleep

    def _headers(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"} if token else {}

    def _call(
        self,
        method: str,
        url: str,
        *,
        token: str = "",
        publishes: bool = False,
        body_errors: bool = True,
        hide: tuple[str, ...] = (),
        **kwargs: Any,
    ) -> dict[str, Any]:
        """``publishes`` marks calls that make content live, where a lost reply is ambiguous."""
        try:
            resp = self._http.request(method, url, headers=self._headers(token), **kwargs)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise SocialError(f"Không kết nối được tới máy chủ {self.service}. Hãy kiểm tra mạng.") from exc
        except httpx.HTTPError as exc:
            raise SocialError(f"Mất kết nối khi đang chờ {self.service} trả lời.", uncertain=publishes) from exc

        try:
            data = resp.json()
        except ValueError:
            data = {}
        if isinstance(data, list) and data:  # Google wraps some errors in a list.
            data = data[0]
        if not isinstance(data, dict):
            data = {}
        if resp.status_code >= 400 or (body_errors and data.get("error")):
            error = data.get("error")
            detail = error.get("message") if isinstance(error, dict) else error
            message = str(detail or data.get("error_message") or f"HTTP {resp.status_code}")
            for secret in (token, *hide):
                if secret:
                    message = message.replace(secret, "***")
            raise SocialError(message, uncertain=publishes and resp.status_code >= 500)
        return data


class MetaClient(ApiClient):
    """Facebook Pages, Instagram, Threads and Muse."""

    # ---- Connecting accounts ----

    def facebook_pages(self, app_id: str, app_secret: str, user_token: str) -> list[dict[str, Any]]:
        """Swap a short user token for long-lived Page tokens, one per manageable Page."""
        long_token = self._call(
            "GET",
            f"{FACEBOOK_API}/oauth/access_token",
            hide=(app_secret, user_token),
            params={
                "grant_type": "fb_exchange_token",
                "client_id": app_id,
                "client_secret": app_secret,
                "fb_exchange_token": user_token,
            },
        ).get("access_token", "")
        data = self._call(
            "GET",
            f"{FACEBOOK_API}/me/accounts",
            token=long_token,
            params={"fields": "id,name,access_token,tasks", "limit": 100},
        )
        pages = [
            {"platform": "facebook", "account_id": str(p["id"]), "name": p.get("name") or p["id"], "token": p["access_token"]}
            for p in data.get("data", [])
            if p.get("access_token") and "CREATE_CONTENT" in (p.get("tasks") or [])
        ]
        if not pages:
            raise SocialError("Token hợp lệ nhưng không thấy Page nào bạn có quyền đăng bài.")
        return pages

    def instagram_account(self, token: str) -> dict[str, Any]:
        data = self._call("GET", f"{INSTAGRAM_API}/me", token=token, params={"fields": "user_id,username"})
        rows = data.get("data")
        me = rows[0] if isinstance(rows, list) and rows else data
        if not me.get("user_id"):
            raise SocialError("Instagram không trả về ID tài khoản. Tài khoản phải là Business hoặc Creator.")
        return {
            "platform": "instagram",
            "account_id": str(me["user_id"]),
            "name": f"@{me.get('username') or me['user_id']}",
            "token": token,
        }

    @staticmethod
    def threads_authorize_url(app_id: str, redirect_uri: str) -> tuple[str, str]:
        state = secrets.token_urlsafe(16)
        query = urlencode(
            {
                "client_id": app_id,
                "redirect_uri": redirect_uri,
                "scope": "threads_basic,threads_content_publish",
                "response_type": "code",
                "state": state,
            }
        )
        return f"https://threads.com/oauth/authorize?{query}", state

    def threads_account(
        self, app_id: str, app_secret: str, redirect_uri: str, returned_url: str, state: str
    ) -> dict[str, Any]:
        """Finish OAuth from the address the browser landed on after consent."""
        query = parse_qs(urlparse(returned_url.strip()).query)
        code = (query.get("code") or [""])[0]
        if not code:
            raise SocialError("Địa chỉ vừa dán không có mã code. Hãy copy cả thanh địa chỉ sau khi bấm cho phép.")
        if not state or (query.get("state") or [""])[0] != state:
            raise SocialError("Địa chỉ này không thuộc lần cấp quyền vừa mở. Hãy bấm mở trang cấp quyền lại.")
        short = self._call(
            "POST",
            "https://graph.threads.com/oauth/access_token",
            hide=(app_secret, code),
            data={
                "client_id": app_id,
                "client_secret": app_secret,
                "grant_type": "authorization_code",
                "redirect_uri": redirect_uri,
                "code": code,
            },
        ).get("access_token", "")
        token = self._call(
            "GET",
            "https://graph.threads.com/access_token",
            hide=(app_secret, short),
            params={"grant_type": "th_exchange_token", "client_secret": app_secret, "access_token": short},
        ).get("access_token", "")
        me = self._call("GET", f"{THREADS_API}/me", token=token, params={"fields": "id,username"})
        return {
            "platform": "threads",
            "account_id": str(me["id"]),
            "name": f"@{me.get('username') or me['id']}",
            "token": token,
        }

    def refresh_token(self, platform: str, token: str) -> str:
        """Extend an Instagram or Threads token by 60 days. Page tokens do not expire."""
        host, grant = {
            "instagram": ("https://graph.instagram.com", "ig_refresh_token"),
            "threads": ("https://graph.threads.com", "th_refresh_token"),
        }[platform]
        data = self._call(
            "GET",
            f"{host}/refresh_access_token",
            hide=(token,),
            params={"grant_type": grant, "access_token": token},
        )
        return data.get("access_token") or token

    # ---- Publishing ----

    def publish(self, account: dict[str, Any], post: dict[str, Any]) -> str:
        platform, token, owner = account["platform"], account["token"], account["account_id"]
        text, media_url = post["text"], post.get("media_url") or ""
        is_video = post.get("media_type") == "video"
        validate_post(platform, text, media_url, post.get("media_type") or "")

        if platform == "facebook":
            if media_url and is_video:
                path, body = "videos", {"file_url": media_url, "description": text}
            elif media_url:
                path, body = "photos", {"url": media_url, "caption": text}
            else:
                path, body = "feed", {"message": text}
                if post.get("link"):
                    body["link"] = post["link"]
            data = self._call("POST", f"{FACEBOOK_API}/{owner}/{path}", token=token, publishes=True, data=body)
            return str(data.get("post_id") or data.get("id") or "")

        if platform == "instagram":
            base, create, finish, status_field = INSTAGRAM_API, "media", "media_publish", "status_code"
            body = {"caption": text}
            body.update({"media_type": "REELS", "video_url": media_url} if is_video else {"image_url": media_url})
        else:
            base, create, finish, status_field = THREADS_API, "threads", "threads_publish", "status"
            body = {"text": text, "media_type": "TEXT"}
            if media_url:
                body.update(
                    {"media_type": "VIDEO", "video_url": media_url}
                    if is_video
                    else {"media_type": "IMAGE", "image_url": media_url}
                )
            if post.get("made_with_ai"):
                body["is_made_with_ai"] = "true"

        container = str(self._call("POST", f"{base}/{owner}/{create}", token=token, data=body).get("id") or "")
        if not container:
            raise SocialError("Meta không trả về mã bài nháp.")
        self._wait_ready(f"{base}/{container}", token, status_field)
        data = self._call(
            "POST", f"{base}/{owner}/{finish}", token=token, publishes=True, data={"creation_id": container}
        )
        return str(data.get("id") or "")

    def _wait_ready(self, url: str, token: str, field: str) -> None:
        # Meta asks for at most one check a minute for five minutes; the first is sooner
        # because text and image containers are normally ready within seconds.
        for delay in (5, 25, 60, 60, 60, 60):
            self._sleep(delay)
            status = self._call("GET", url, token=token, params={"fields": field}).get(field)
            if status == "FINISHED":
                return
            if status in ("ERROR", "EXPIRED"):
                raise SocialError("Meta không xử lý được ảnh/video. Hãy kiểm tra link và định dạng file.")
        raise SocialError("Meta xử lý media quá lâu. Bài chưa được đăng, bạn có thể thử lại.")

    # ---- Muse ----

    def check_muse(self, api_key: str) -> list[str]:
        """List models: proves the key works without spending tokens."""
        data = self._call("GET", f"{MUSE_API}/models", token=api_key)
        return [str(m.get("id")) for m in data.get("data", []) if isinstance(m, dict)]

    def write_caption(self, api_key: str, model: str, brief: str, platform: str) -> str:
        if not brief.strip():
            raise SocialError("Hãy nhập thông tin sản phẩm hoặc ý chính trước.")
        limit = 350 if platform == "threads" else 900
        data = self._call(
            "POST",
            f"{MUSE_API}/chat/completions",
            token=api_key,
            json={
                "model": model,
                "reasoning_effort": "low",
                "max_completion_tokens": 4000,
                "messages": [
                    {
                        "role": "developer",
                        "content": (
                            "Bạn viết bài mạng xã hội bằng tiếng Việt tự nhiên, đúng chính tả. "
                            "Chỉ dùng thông tin người dùng cung cấp. Không bịa giá, khuyến mãi, "
                            "công dụng, trải nghiệm cá nhân hay đánh giá của khách. "
                            f"Viết cho {PLATFORMS.get(platform, 'mạng xã hội')}, tối đa {limit} ký tự, "
                            "không chèn link. Chỉ trả về nội dung bài."
                        ),
                    },
                    {"role": "user", "content": brief.strip()},
                ],
            },
        )
        choices = data.get("choices") or [{}]
        text = str((choices[0].get("message") or {}).get("content") or "").strip()
        if not text:
            raise SocialError("Muse không trả về nội dung. Hãy thử lại.")
        return text


class SocialStore:
    """Accounts, Muse settings and the post queue in one atomically written JSON file."""

    def __init__(self, path: str | Path, encrypt: Callable[[str], str], decrypt: Callable[[str], str]) -> None:
        self.path = Path(path)
        self._encrypt = encrypt
        self._decrypt = decrypt
        self._lock = threading.RLock()
        self._data: dict[str, Any] = {"muse": {}, "credentials": {}, "accounts": [], "posts": []}
        if self.path.exists():
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            self._data.update({k: loaded[k] for k in self._data if k in loaded})
        # The app stopped mid-publish: the post may be live, so never resend it silently.
        for post in self._data["posts"]:
            if post["status"] == "publishing":
                post.update(status="uncertain", error="App bị đóng khi đang đăng. Hãy kiểm tra trên trang.")

    def _save(self) -> None:
        write_json_atomic(self.path, self._data)

    # Accounts: tokens are only decrypted by account_with_token().

    def accounts(self, platform: str = "") -> list[dict[str, Any]]:
        with self._lock:
            return [
                {k: v for k, v in acc.items() if k != "token"}
                for acc in self._data["accounts"]
                if not platform or acc["platform"] == platform
            ]

    def account_with_token(self, account_key: str) -> dict[str, Any] | None:
        with self._lock:
            for acc in self._data["accounts"]:
                if acc["id"] == account_key:
                    return {**acc, "token": self._decrypt(acc["token"])}
        return None

    def save_account(self, account: dict[str, Any]) -> None:
        with self._lock:
            key = f"{account['platform']}:{account['account_id']}"
            record = {
                "id": key,
                "platform": account["platform"],
                "account_id": account["account_id"],
                "name": account["name"],
                "token": self._encrypt(account["token"]),
                "token_at": _now().isoformat(),
            }
            self._data["accounts"] = [a for a in self._data["accounts"] if a["id"] != key] + [record]
            self._save()

    def remove_account(self, account_key: str) -> None:
        with self._lock:
            self._data["accounts"] = [a for a in self._data["accounts"] if a["id"] != account_key]
            self._save()

    def note_refresh_failure(self, account_key: str) -> None:
        with self._lock:
            for acc in self._data["accounts"]:
                if acc["id"] == account_key:
                    acc["refresh_failed_at"] = _now().isoformat()
            self._save()

    def set_muse(self, api_key: str, model: str) -> None:
        with self._lock:
            self._data["muse"] = {"key": self._encrypt(api_key), "model": model}
            self._save()

    def clear_muse(self) -> None:
        with self._lock:
            self._data["muse"] = {}
            self._save()

    def muse(self) -> tuple[str, str]:
        with self._lock:
            cfg = self._data["muse"]
            return (self._decrypt(cfg["key"]) if cfg.get("key") else "", cfg.get("model") or MUSE_MODELS[0])

    def has_muse(self) -> bool:
        with self._lock:
            return bool(self._data["muse"].get("key"))

    # Other service keys (Gemini, R2), stored as one encrypted JSON object each.

    def set_credential(self, name: str, values: dict[str, str]) -> None:
        with self._lock:
            self._data["credentials"][name] = self._encrypt(json.dumps(values))
            self._save()

    def credential(self, name: str) -> dict[str, str]:
        with self._lock:
            sealed = self._data["credentials"].get(name)
            return json.loads(self._decrypt(sealed)) if sealed else {}

    def has_credential(self, name: str) -> bool:
        with self._lock:
            return name in self._data["credentials"]

    def clear_credential(self, name: str) -> None:
        with self._lock:
            self._data["credentials"].pop(name, None)
            self._save()

    # Posts

    def posts(self) -> list[dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._data["posts"])

    def add_post(self, post: dict[str, Any], when: datetime | None = None) -> dict[str, Any]:
        with self._lock:
            record = {
                **post,
                "id": uuid.uuid4().hex,
                "status": "scheduled",
                "due_at": (when or _now()).isoformat(),
                "result_id": "",
                "error": "",
            }
            self._data["posts"].append(record)
            self._save()
            return dict(record)

    def update_post(self, post_id: str, **changes: Any) -> None:
        with self._lock:
            for post in self._data["posts"]:
                if post["id"] == post_id:
                    post.update(changes)
            self._save()

    def delete_post(self, post_id: str) -> bool:
        with self._lock:
            keep = [p for p in self._data["posts"] if p["id"] != post_id or p["status"] == "publishing"]
            removed = len(keep) != len(self._data["posts"])
            self._data["posts"] = keep
            if removed:
                self._save()
            return removed

    def retry_post(self, post_id: str) -> None:
        with self._lock:
            for post in self._data["posts"]:
                if post["id"] == post_id and post["status"] in ("failed", "missed", "uncertain"):
                    post.update(status="scheduled", due_at=_now().isoformat(), error="")
            self._save()

    def claim_due(self) -> dict[str, Any] | None:
        """Atomically take the next due post so two workers cannot send the same one."""
        with self._lock:
            now, changed, claimed = _now(), False, None
            for post in self._data["posts"]:
                if post["status"] != "scheduled":
                    continue
                due = datetime.fromisoformat(post["due_at"])
                if due > now:
                    continue
                changed = True
                if now - due > MISSED_AFTER:
                    post.update(status="missed", error="App không mở lúc đến giờ đăng.")
                    continue
                post["status"] = "publishing"
                claimed = dict(post)
                break
            if changed:
                self._save()
            return claimed


class SocialService:
    """Runs the queue in the background while the app is open."""

    def __init__(
        self,
        store: SocialStore,
        client: MetaClient | None = None,
        upload: Callable[[str], str] | None = None,
    ) -> None:
        self.store = store
        self._upload = upload
        self.client = client or MetaClient()
        self._busy = threading.Lock()

    def kick(self) -> None:
        threading.Thread(target=self.run_once, name="social-publish", daemon=True).start()

    def run_once(self) -> None:
        if not self._busy.acquire(blocking=False):
            return
        try:
            self._refresh_tokens()
            while (post := self.store.claim_due()) is not None:
                self._publish(post)
        finally:
            self._busy.release()

    def _publish(self, post: dict[str, Any]) -> None:
        try:
            account = self.store.account_with_token(post["account_key"])
            if account is None:
                raise SocialError("Tài khoản này đã bị ngắt kết nối.")
            if post.get("media_path"):
                if not Path(post["media_path"]).is_file():
                    raise SocialError("Không còn thấy file ảnh/video trên máy.")
                if self._upload is None:
                    raise SocialError("Chưa kết nối Cloudflare R2 để gửi file từ máy.")
                post = {**post, "media_url": self._upload(post["media_path"])}
            result = self.client.publish(account, post)
        except SocialError as exc:
            self.store.update_post(post["id"], status="uncertain" if exc.uncertain else "failed", error=str(exc))
        except Exception as exc:  # A worker crash must not leave the post stuck as "publishing".
            self.store.update_post(post["id"], status="uncertain", error=f"Lỗi không mong đợi: {type(exc).__name__}")
        else:
            self.store.update_post(post["id"], status="published", result_id=result, error="")

    def _refresh_tokens(self) -> None:
        now = _now()
        for acc in self.store.accounts():
            if acc["platform"] == "facebook" or now - datetime.fromisoformat(acc["token_at"]) < REFRESH_EVERY:
                continue
            failed_at = acc.get("refresh_failed_at")
            if failed_at and now - datetime.fromisoformat(failed_at) < timedelta(days=1):
                continue
            try:
                full = self.store.account_with_token(acc["id"])
                if full:
                    full["token"] = self.client.refresh_token(acc["platform"], full["token"])
                    self.store.save_account(full)
            except Exception:
                self.store.note_refresh_failure(acc["id"])
