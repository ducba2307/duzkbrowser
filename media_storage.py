"""Short-lived public links for local media, stored in the user's Cloudflare R2 bucket.

Meta downloads photos and videos from a URL, so local files need one. Links are
presigned (AWS Signature V4), which keeps the bucket itself private.
"""

from __future__ import annotations

import hashlib
import hmac
import mimetypes
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

import httpx

import social_publish as sp

LINK_SECONDS = 24 * 3600


def presign_url(
    method: str,
    host: str,
    path: str,
    *,
    access_key: str,
    secret_key: str,
    expires: int,
    region: str = "auto",
    now: datetime | None = None,
) -> str:
    now = now or datetime.now(timezone.utc)
    stamp, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    scope = f"{day}/{region}/s3/aws4_request"
    canonical_path = quote(path, safe="/~")
    params = {
        "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
        "X-Amz-Credential": f"{access_key}/{scope}",
        "X-Amz-Date": stamp,
        "X-Amz-Expires": str(expires),
        "X-Amz-SignedHeaders": "host",
    }
    query = "&".join(f"{key}={quote(value, safe='~')}" for key, value in sorted(params.items()))
    canonical = f"{method}\n{canonical_path}\n{query}\nhost:{host}\n\nhost\nUNSIGNED-PAYLOAD"
    to_sign = f"AWS4-HMAC-SHA256\n{stamp}\n{scope}\n{hashlib.sha256(canonical.encode()).hexdigest()}"
    key = f"AWS4{secret_key}".encode()
    for part in (day, region, "s3", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    return f"https://{host}{canonical_path}?{query}&X-Amz-Signature={signature}"


def uploader(store: sp.SocialStore) -> Callable[[str], str]:
    """Upload with whatever R2 key is saved at the time of publishing."""

    def upload(path: str) -> str:
        values = store.credential("r2")
        if not values:
            raise sp.SocialError("Chưa kết nối Cloudflare R2 để gửi file từ máy.")
        return R2Storage(**values).upload(path)

    return upload


class R2Storage:
    def __init__(self, account_id: str, access_key: str, secret_key: str, bucket: str, http: Any = None) -> None:
        self._host = f"{account_id}.r2.cloudflarestorage.com"
        self._keys = {"access_key": access_key, "secret_key": secret_key}
        self._bucket = bucket
        self._http = http or httpx.Client(timeout=httpx.Timeout(300.0, connect=15.0))

    def _url(self, method: str, key: str, expires: int) -> str:
        return presign_url(method, self._host, f"/{self._bucket}/{key}", expires=expires, **self._keys)

    def _put(self, key: str, data: bytes, content_type: str) -> None:
        try:
            resp = self._http.put(self._url("PUT", key, 3600), content=data, headers={"Content-Type": content_type})
        except httpx.HTTPError as exc:
            raise sp.SocialError("Không tải được file lên Cloudflare R2. Hãy kiểm tra mạng.") from exc
        if resp.status_code == 403:
            raise sp.SocialError("Cloudflare R2 từ chối. Kiểm tra key và quyền Object Read & Write của bucket.")
        if resp.status_code == 404:
            raise sp.SocialError("Không tìm thấy bucket R2. Kiểm tra Account ID và tên bucket.")
        if resp.status_code >= 400:
            raise sp.SocialError(f"Cloudflare R2 báo lỗi HTTP {resp.status_code}.")

    def upload(self, path: str | Path) -> str:
        """Upload a file and return an https link that works for one day."""
        source = Path(path)
        key = f"duzk/{uuid.uuid4().hex}{source.suffix.lower()}"
        self._put(key, source.read_bytes(), mimetypes.guess_type(source.name)[0] or "application/octet-stream")
        return self._url("GET", key, LINK_SECONDS)

    def check(self) -> None:
        """Write and read back a tiny object, the same way publishing does."""
        self._put("duzk/check.txt", b"ok", "text/plain")
        try:
            resp = self._http.get(self._url("GET", "duzk/check.txt", 60))
        except httpx.HTTPError as exc:
            raise sp.SocialError("Đã ghi được nhưng không đọc lại được từ Cloudflare R2.") from exc
        if resp.status_code != 200:
            raise sp.SocialError("Key R2 ghi được nhưng không đọc được. Cần quyền Object Read & Write.")
