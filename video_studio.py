"""Turn real product photos and clips into short vertical affiliate videos.

Gemini writes scripts and reads them aloud. An optional AI clip illustrates the
opening line only; the product itself is always shown with the user's own media.
"""

from __future__ import annotations

import base64
import binascii
import copy
import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import threading
import uuid
import wave
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import social_publish as sp

GEMINI_API = "https://generativelanguage.googleapis.com/v1beta"
TEXT_MODEL = os.environ.get("DUZK_GEMINI_TEXT_MODEL") or "gemini-3.8-flash"
FALLBACK_TEXT_MODEL = os.environ.get("DUZK_GEMINI_FALLBACK_TEXT_MODEL") or "gemini-2.5-flash"
VOICE_MODEL = os.environ.get("DUZK_GEMINI_VOICE_MODEL") or "gemini-3.8-flash-tts"
CLIP_MODEL = os.environ.get("DUZK_GEMINI_CLIP_MODEL") or "gemini-omni-1.2-flash"
MUSE_CLIP_MODEL = os.environ.get("DUZK_MUSE_CLIP_MODEL") or "muse-video-2.0"


def resolve_gemini_models(config_path: str | Path | None = None) -> dict[str, str]:
    """Return active Gemini/Muse model names honoring env vars and optional data/video_models.json."""
    models = {
        "text": TEXT_MODEL,
        "fallback_text": FALLBACK_TEXT_MODEL,
        "voice": VOICE_MODEL,
        "clip": CLIP_MODEL,
        "muse_clip": MUSE_CLIP_MODEL,
    }
    if config_path:
        path = Path(config_path)
        if path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for k in models:
                        if raw.get(k):
                            models[k] = str(raw[k]).strip()
            except Exception:
                pass
    return models

CLIP_SECONDS = 5
MAX_SCRIPTS = 20
# engine: (label, USD per opening clip at 720p)
CLIP_ENGINES: dict[str, tuple[str, float]] = {
    "none": ("Không dùng clip AI", 0.0),
    "gemini": ("Gemini Omni", 0.07 * CLIP_SECONDS),
    "muse": ("Muse Video 2", 0.08 * CLIP_SECONDS),
}
VOICES = {
    "Kore": "Kore (chắc giọng)",
    "Leda": "Leda (trẻ trung)",
    "Achird": "Achird (thân thiện)",
    "Puck": "Puck (vui tươi)",
    "Charon": "Charon (rõ ràng)",
}
IMAGE_TYPES = {".jpg", ".jpeg", ".png", ".webp"}
VIDEO_TYPES = {".mp4", ".mov", ".mkv", ".webm"}
AI_VOICE_NOTE = "(Giọng đọc tạo bằng AI.)"
AI_CLIP_NOTE = "(Cảnh mở đầu và giọng đọc tạo bằng AI.)"

STATUS_LABELS = {
    "draft": "Kịch bản",
    "queued": "Chờ tạo",
    "rendering": "Đang tạo",
    "ready": "Chờ duyệt",
    "scheduled": "Đã duyệt",
    "failed": "Lỗi",
}

WIDTH, HEIGHT, FPS = 1080, 1920, 30

SCRIPT_SCHEMA = {
    "type": "object",
    "properties": {
        "scripts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "angle": {"type": "string", "description": "Góc nhìn của video, tối đa 8 từ"},
                    "lines": {"type": "array", "items": {"type": "string"}, "description": "4 đến 7 câu lời đọc"},
                    "caption": {"type": "string", "description": "Caption đăng kèm, tối đa 250 ký tự, không có link"},
                    "clip_prompt": {
                        "type": "string",
                        "description": "English description of one realistic scene illustrating the first line",
                    },
                },
                "required": ["angle", "lines", "caption", "clip_prompt"],
            },
        }
    },
    "required": ["scripts"],
}


class GeminiClient(sp.ApiClient):
    service = "Google"

    def _headers(self, token: str) -> dict[str, str]:
        return {"x-goog-api-key": token}

    def check(self, api_key: str) -> None:
        """List models: proves the key works without generating anything."""
        self._call("GET", f"{GEMINI_API}/models", token=api_key, params={"pageSize": 1})

    def _output(self, api_key: str, kind: str, body: dict[str, Any], timeout: float) -> str:
        data = self._call("POST", f"{GEMINI_API}/interactions", token=api_key, json=body, timeout=timeout)
        found = [
            item
            for step in data.get("steps", [])
            if step.get("type") == "model_output"
            for item in step.get("content", [])
            if item.get("type") == kind
        ]
        if kind == "text":
            result = "".join(item.get("text", "") for item in found)
        else:
            result = found[-1].get("data", "") if found else ""
        if not result:
            raise sp.SocialError("Google không trả về kết quả, có thể do bộ lọc nội dung. Hãy sửa kịch bản rồi thử lại.")
        return result

    def _generate_content_text(self, api_key: str, model: str, prompt: str, timeout: float) -> str:
        """Fallback to standard Gemini generateContent API when /interactions returns 404/400."""
        data = self._call(
            "POST",
            f"{GEMINI_API}/models/{model}:generateContent",
            token=api_key,
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "responseMimeType": "application/json",
                    "responseSchema": SCRIPT_SCHEMA,
                },
            },
            timeout=timeout,
        )
        candidates = data.get("candidates") or []
        parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
        text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
        if not text:
            raise sp.SocialError("Google không trả về kịch bản nào. Hãy thử lại.")
        return text

    def write_scripts(self, api_key: str, product: dict[str, Any], count: int) -> list[dict[str, Any]]:
        prompt = (
            f"Viết {count} kịch bản video dọc 15 đến 30 giây bằng tiếng Việt cho sản phẩm dưới đây.\n"
            "Mỗi kịch bản phải có một góc nhìn khác hẳn nhau, ví dụ: vấn đề thường gặp, cách dùng, "
            "mẹo chọn mua, ai không nên mua, so sánh cách làm cũ và mới.\n"
            "Quy tắc: chỉ dùng thông tin được cung cấp. Không bịa giá, khuyến mãi, công dụng, số liệu. "
            "Không đóng vai khách hàng và không kể trải nghiệm cá nhân. Không hứa hẹn quá mức.\n"
            "Lời đọc có 4 đến 7 câu ngắn, mỗi câu tối đa 18 từ, câu đầu nêu ngay điều người xem quan tâm.\n"
            "clip_prompt tả một cảnh đời thường cho câu đầu, không có sản phẩm, logo, chữ hay người nói.\n\n"
            f"Sản phẩm: {product['name']}\n"
            f"Người xem: {product.get('audience') or 'người mua hàng phổ thông'}\n"
            f"Thông tin đúng:\n{product['facts']}"
        )
        try:
            raw = self._output(
                api_key,
                "text",
                {
                    "model": TEXT_MODEL,
                    "input": prompt,
                    "response_format": {"type": "text", "mime_type": "application/json", "schema": SCRIPT_SCHEMA},
                },
                180,
            )
        except sp.SocialError as first_err:
            err_l = str(first_err).lower()
            if any(tok in err_l for tok in ("404", "not found", "không tồn tại", "400", "invalid", "unsupported")):
                raw = self._generate_content_text(api_key, FALLBACK_TEXT_MODEL, prompt, 180)
            else:
                raise
        try:
            items = json.loads(raw)["scripts"]
            scripts = [
                {
                    "angle": str(item["angle"]).strip(),
                    "lines": [" ".join(str(line).split()) for line in item["lines"] if str(line).strip()],
                    "caption": str(item["caption"]).strip(),
                    "clip_prompt": str(item["clip_prompt"]).strip(),
                }
                for item in items
            ]
        except (ValueError, KeyError, TypeError) as exc:
            raise sp.SocialError("Google trả về kịch bản sai định dạng. Hãy thử lại.") from exc
        scripts = [script for script in scripts if script["lines"]][:count]
        if not scripts:
            raise sp.SocialError("Google không trả về kịch bản nào. Hãy thử lại.")
        return scripts

    def speak(self, api_key: str, text: str, voice: str) -> bytes:
        return _decode(
            self._output(
                api_key,
                "audio",
                {
                    "model": VOICE_MODEL,
                    "input": [
                        {
                            "type": "user_input",
                            "content": [
                                {
                                    "type": "text",
                                    "text": text,
                                    "annotations": [
                                        {"type": "speech_metadata", "style": "natural, friendly Vietnamese narrator"}
                                    ],
                                }
                            ],
                        }
                    ],
                    "response_format": {"type": "audio"},
                    "generation_config": {"speech_config": [{"voice": voice}]},
                },
                180,
            )
        )

    def make_clip(self, api_key: str, prompt: str) -> bytes:
        return _decode(
            self._output(
                api_key,
                "video",
                {
                    "model": CLIP_MODEL,
                    "input": clip_instructions(prompt),
                    "response_format": {
                        "type": "video",
                        "aspect_ratio": "9:16",
                        "resolution": "720p",
                        "duration": f"{CLIP_SECONDS}s",
                    },
                },
                600,
            )
        )


class ClipRejected(sp.SocialError):
    """The provider finished the job without a clip, so waiting longer is pointless."""


class MuseVideoClient(sp.ApiClient):
    def start(self, api_key: str, prompt: str) -> str:
        data = self._call(
            "POST",
            f"{sp.MUSE_API}/videos",
            token=api_key,
            json={
                "model": MUSE_CLIP_MODEL,
                "prompt": clip_instructions(prompt),
                "duration": CLIP_SECONDS,
                "ratio": "9:16",
            },
        )
        return str(data["id"])

    def finish(self, api_key: str, job_id: str) -> bytes:
        url = f"{sp.MUSE_API}/videos/{job_id}"
        for _ in range(60):
            job = self._call("GET", url, token=api_key, body_errors=False)
            if job.get("status") == "completed":
                resp = self._http.request("GET", f"{url}/content", headers=self._headers(api_key))
                if resp.status_code != 200:
                    raise sp.SocialError(f"Không tải được clip từ Muse (HTTP {resp.status_code}).")
                return resp.content
            if job.get("status") == "failed":
                detail = (job.get("error") or {}).get("message") or "không rõ lý do"
                raise ClipRejected(f"Muse không tạo được clip: {detail}")
            self._sleep(15)
        raise sp.SocialError("Muse tạo clip quá lâu. Bấm Tạo video lần nữa để tiếp tục chờ, không bị tính tiền lại.")


def clip_instructions(prompt: str) -> str:
    return (
        f"{prompt}\nRealistic vertical smartphone footage, one continuous shot. "
        "No brand names, no logos, no on-screen text, nobody speaking."
    )


def _decode(data: str) -> bytes:
    try:
        return base64.b64decode(data, validate=True)
    except binascii.Error as exc:
        raise sp.SocialError("Google trả về file bị lỗi. Hãy thử lại.") from exc


# ---- Rendering ----


def render_local_slideshow(
    media_paths: list[str | Path],
    output_path: str | Path,
    *,
    seconds_per_image: float = 3.0,
) -> Path:
    """Assemble local product images into a 9:16 vertical MP4 via FFmpeg without any paid AI API."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise sp.SocialError("Chưa cài ffmpeg trên máy để ghép video local.")
    valid = [Path(p).resolve() for p in media_paths if Path(p).is_file() and Path(p).suffix.lower() in IMAGE_TYPES]
    if not valid:
        raise sp.SocialError("Cần ít nhất 1 file ảnh (.jpg/.png/.webp) để ghép video local.")
    out = Path(output_path).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    dur = max(1.0, float(seconds_per_image))
    cmd: list[str] = [ffmpeg, "-y"]
    filters: list[str] = []
    for idx, img in enumerate(valid):
        cmd.extend(["-loop", "1", "-t", f"{dur:g}", "-i", str(img)])
        filters.append(
            f"[{idx}:v]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={WIDTH}:{HEIGHT},setsar=1,fps={FPS}[v{idx}]"
        )
    concat_inputs = "".join(f"[v{i}]" for i in range(len(valid)))
    filters.append(f"{concat_inputs}concat=n={len(valid)}:v=1:a=0[vout]")
    cmd.extend([
        "-filter_complex",
        ";".join(filters),
        "-map",
        "[vout]",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(out),
    ])
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
    if proc.returncode != 0 or not out.is_file():
        raise sp.SocialError(f"FFmpeg ghép video thất bại: {(proc.stderr or '')[-240:]}")
    return out


def find_ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    # winget adds this folder to PATH, but only programs started afterwards see the change.
    link = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe"
    return str(link) if link.is_file() else ""


def wav_seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as fh:
        frames = fh.readframes(fh.getnframes())
        return len(frames) / (fh.getframerate() * fh.getnchannels() * fh.getsampwidth())


def split_caption(text: str, limit: int = 42) -> list[str]:
    """Break a spoken line into short on-screen chunks at word boundaries."""
    chunks: list[str] = []
    for word in text.split():
        if chunks and len(chunks[-1]) + 1 + len(word) <= limit:
            chunks[-1] += f" {word}"
        else:
            chunks.append(word)
    return chunks


def _ass_time(seconds: float) -> str:
    centis = round(seconds * 100)
    return f"{centis // 360000}:{centis // 6000 % 60:02d}:{centis // 100 % 60:02d}.{centis % 100:02d}"


def build_subtitles(text: str, seconds: float, *, ai_label: bool) -> str:
    def clean(value: str) -> str:
        return value.replace("\\", "/").replace("{", "(").replace("}", ")")

    chunks = split_caption(clean(text))
    total = sum(len(chunk) for chunk in chunks) or 1
    events, start = [], 0.0
    for chunk in chunks:
        end = start + seconds * len(chunk) / total
        events.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Main,,0,0,0,,{chunk}")
        start = end
    if ai_label:
        events.append(f"Dialogue: 0,{_ass_time(0)},{_ass_time(seconds + 1)},Label,,0,0,0,,Cảnh minh họa tạo bằng AI")
    return (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {WIDTH}\nPlayResY: {HEIGHT}\nWrapStyle: 0\n\n"
        "[V4+ Styles]\n"
        "Format: Name,Fontname,Fontsize,PrimaryColour,OutlineColour,BackColour,Bold,BorderStyle,Outline,Shadow,"
        "Alignment,MarginL,MarginR,MarginV,Encoding\n"
        "Style: Main,Arial,72,&H00FFFFFF,&H00101010,&H00000000,-1,1,5,0,2,90,90,460,1\n"
        "Style: Label,Arial,36,&H00FFFFFF,&H00101010,&H00000000,0,1,3,0,8,60,60,150,1\n\n"
        "[Events]\nFormat: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text\n" + "\n".join(events) + "\n"
    )


def _run_ffmpeg(ffmpeg: str, args: list[str], cwd: Path) -> None:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        done = subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *args],
            cwd=cwd,
            capture_output=True,
            timeout=600,
            check=False,
            creationflags=flags,
        )
    except subprocess.TimeoutExpired as exc:
        raise sp.SocialError("Ghép video quá lâu nên đã dừng. Hãy thử với clip ngắn hơn.") from exc
    except OSError as exc:
        raise sp.SocialError("Không chạy được ffmpeg. Hãy xem hướng dẫn cài ở tab Kết nối.") from exc
    if done.returncode:
        detail = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise sp.SocialError(f"ffmpeg báo lỗi: {detail[-1][:200] if detail else done.returncode}")


def render_segment(
    ffmpeg: str, visual: Path, voice: Path, text: str, output: Path, *, ai_label: bool
) -> float:
    """One spoken line over one photo or clip, letterboxed onto a blurred copy of itself."""
    seconds = wav_seconds(voice) + 0.3
    workdir = output.parent
    subtitles = output.with_suffix(".ass")
    subtitles.write_text(build_subtitles(text, seconds - 0.3, ai_label=ai_label), encoding="utf-8")
    is_image = visual.suffix.lower() in IMAGE_TYPES
    source = ["-loop", "1", "-framerate", str(FPS)] if is_image else ["-stream_loop", "-1"]
    motion = (
        f"scale=w='trunc({WIDTH}*(1+0.06*t/{seconds:.2f})/2)*2':h=-2:eval=frame,crop={WIDTH}:{HEIGHT}," if is_image else ""
    )
    # Subtitles are referenced by bare name from cwd: Windows drive colons break filter syntax.
    graph = (
        f"[0:v]fps={FPS},split[a][b];"
        f"[a]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,crop={WIDTH}:{HEIGHT},boxblur=30:2[bg];"
        f"[b]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2,{motion}ass={subtitles.name},setsar=1,format=yuv420p[v];"
        "[1:a]aresample=48000,aformat=channel_layouts=stereo,apad[s]"
    )
    _run_ffmpeg(
        ffmpeg,
        [*source, "-i", str(visual), "-i", str(voice), "-filter_complex", graph, "-map", "[v]", "-map", "[s]"]
        + ["-t", f"{seconds:.2f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]
        + ["-c:a", "aac", "-b:a", "160k", str(output)],
        workdir,
    )
    return seconds


def join_segments(ffmpeg: str, segments: list[Path], output: Path) -> None:
    listing = output.parent / "segments.txt"
    listing.write_text("".join(f"file '{seg.name}'\n" for seg in segments), encoding="utf-8")
    partial = output.with_name("joining.mp4")
    base_cmd = ["-f", "concat", "-safe", "0", "-i", listing.name, "-c:v", "copy"]
    tail_cmd = ["-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-movflags", "+faststart", partial.name]
    try:
        _run_ffmpeg(ffmpeg, [*base_cmd, "-af", "loudnorm=I=-16:TP=-1.5", *tail_cmd], output.parent)
    except sp.SocialError:
        # ffmpeg 8.x loudnorm can emit NaN on pure-silence audio (-inf LUFS); fall back to dynaudnorm.
        _run_ffmpeg(ffmpeg, [*base_cmd, "-af", "dynaudnorm=f=150:g=15", *tail_cmd], output.parent)
    os.replace(partial, output)


# ---- Order reports ----


def parse_money(value: str) -> float:
    """Read both 12.500 (Vietnamese thousands) and 12.50 (decimal) styles."""
    text = re.sub(r"[^\d.,\-]", "", value or "")
    if not re.search(r"\d", text):
        return 0.0
    last = max(text.rfind("."), text.rfind(","))
    if last >= 0:
        whole, tail = text[:last], text[last + 1 :]
        separators = {ch for ch in text if ch in ".,"}
        is_decimal = len(separators) == 2 or (text.count(text[last]) == 1 and len(tail) != 3)
        text = re.sub(r"[.,]", "", whole) + (f".{tail}" if is_decimal else tail)
    try:
        return float(text)
    except ValueError:
        return 0.0


def _column(headers: list[str], *needles: str) -> int | None:
    lowered = [header.strip().lower() for header in headers]
    for needle in needles:
        for index, header in enumerate(lowered):
            if needle in header:
                return index
    return None


def read_order_report(raw: bytes, codes: set[str]) -> dict[str, dict[str, Any]]:
    """Match report rows to videos by finding a video code in any cell (usually a Sub ID)."""
    for encoding in ("utf-8-sig", "utf-16", "cp1258"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeError:
            continue
    else:
        raise sp.SocialError("Không đọc được file. Hãy xuất lại dưới dạng CSV UTF-8.")
    first = text.split("\n", 1)[0]
    delimiter = max(",;\t", key=first.count)
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    if len(rows) < 2:
        raise sp.SocialError("File báo cáo không có dòng dữ liệu nào.")
    headers = rows[0]
    order_col = _column(headers, "order id", "mã đơn", "id đơn", "order_id", "conversion id", "transaction")
    money_col = _column(
        headers, "tổng hoa hồng", "net commission", "total commission", "hoa hồng ròng", "hoa hồng", "commission"
    )
    status_col = _column(headers, "trạng thái", "status")
    if order_col is None or money_col is None:
        raise sp.SocialError("Không thấy cột mã đơn hoặc hoa hồng trong file. Hãy dùng báo cáo chi tiết theo đơn.")

    orders: dict[str, dict[str, Any]] = {}
    for row in rows[1:]:
        if len(row) <= max(order_col, money_col):
            continue
        tokens = {token for cell in row for token in re.findall(r"v[0-9a-f]{8}", cell.lower())}
        code = next(iter(tokens & codes), None)
        if code is None:
            continue
        status = row[status_col].strip() if status_col is not None and len(row) > status_col else ""
        cancelled = bool(re.search(r"hủy|huỷ|cancel|reject|từ chối|invalid|không hợp lệ", status.lower()))
        order = orders.setdefault(
            f"{code}:{row[order_col].strip()}", {"video": code, "commission": 0.0, "cancelled": cancelled}
        )
        # One order can span several item rows.
        order["commission"] += parse_money(row[money_col])
        order["cancelled"] = order["cancelled"] and cancelled
    return orders


# ---- State ----


class VideoStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._data: dict[str, Any] = {"videos": [], "orders": {}}
        if self.path.exists():
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            self._data.update({k: loaded[k] for k in self._data if k in loaded})
        # Never resume paid work by itself after a restart.
        for video in self._data["videos"]:
            if video["status"] in ("queued", "rendering"):
                video.update(status="failed", error="App bị đóng khi đang tạo. Bấm Tạo video để làm tiếp.")

    def _save(self) -> None:
        sp.write_json_atomic(self.path, self._data)

    def videos(self) -> list[dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._data["videos"])

    def get(self, video_id: str) -> dict[str, Any] | None:
        return next((video for video in self.videos() if video["id"] == video_id), None)

    def add(self, product: dict[str, Any], script: dict[str, Any], link_for: Callable[[str], str]) -> None:
        with self._lock:
            code = f"v{uuid.uuid4().hex[:8]}"
            self._data["videos"].append(
                {
                    **script,
                    "id": code,
                    "product": product["name"],
                    "media": list(product["media"]),
                    "voice": product["voice"],
                    "clip_engine": product["clip_engine"],
                    "link": link_for(code),
                    "status": "draft",
                    "error": "",
                    "path": "",
                    "seconds": 0.0,
                    "cost": 0.0,
                    "viewed": False,
                    "created_at": datetime.now().isoformat(timespec="seconds"),
                }
            )
            self._save()

    def update(self, video_id: str, **changes: Any) -> None:
        with self._lock:
            for video in self._data["videos"]:
                if video["id"] == video_id:
                    video.update(changes)
            self._save()

    def delete(self, video_id: str) -> None:
        with self._lock:
            self._data["videos"] = [v for v in self._data["videos"] if v["id"] != video_id]
            self._save()

    def claim(self) -> dict[str, Any] | None:
        with self._lock:
            for video in self._data["videos"]:
                if video["status"] == "queued":
                    video["status"] = "rendering"
                    self._save()
                    return copy.deepcopy(video)
        return None

    def import_orders(self, raw: bytes) -> int:
        """Later reports replace earlier rows, so importing twice never double counts."""
        with self._lock:
            orders = read_order_report(raw, {video["id"] for video in self._data["videos"]})
            self._data["orders"].update(orders)
            self._save()
            return len(orders)

    def results(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = []
            for video in self._data["videos"]:
                orders = [o for o in self._data["orders"].values() if o["video"] == video["id"] and not o["cancelled"]]
                rows.append(
                    {
                        "id": video["id"],
                        "product": video["product"],
                        "angle": video["angle"],
                        "status": video["status"],
                        "cost": video["cost"],
                        "orders": len(orders),
                        "commission": sum(o["commission"] for o in orders),
                    }
                )
            return sorted(rows, key=lambda row: (row["commission"], row["orders"]), reverse=True)


class VideoService:
    """Writes scripts on request and renders queued videos one at a time."""

    def __init__(
        self,
        store: VideoStore,
        out_dir: str | Path,
        gemini_key: Callable[[], str],
        muse_key: Callable[[], str],
        gemini: GeminiClient | None = None,
        muse: MuseVideoClient | None = None,
    ) -> None:
        self.store = store
        self.out_dir = Path(out_dir)
        self._gemini_key = gemini_key
        self._muse_key = muse_key
        self.gemini = gemini or GeminiClient()
        self.muse = muse or MuseVideoClient()
        self._busy = threading.Lock()

    def write_scripts(self, product: dict[str, Any], count: int, link_for: Callable[[str], str]) -> int:
        if not product["name"].strip() or not product["facts"].strip():
            raise sp.SocialError("Hãy nhập tên sản phẩm và ít nhất một thông tin đúng về nó.")
        if not product["media"]:
            raise sp.SocialError("Hãy thêm ít nhất một ảnh hoặc clip thật của sản phẩm.")
        key = self._gemini_key()
        if not key:
            raise sp.SocialError("Chưa kết nối Gemini. Xem hướng dẫn ở tab Kết nối.")
        scripts = self.gemini.write_scripts(key, product, max(1, min(count, MAX_SCRIPTS)))
        for script in scripts:
            self.store.add(product, script, link_for)
        return len(scripts)

    def enqueue(self, video_ids: list[str]) -> None:
        for video_id in video_ids:
            self.store.update(video_id, status="queued", error="")
        threading.Thread(target=self.run_once, name="video-render", daemon=True).start()

    def run_once(self) -> None:
        # Loop so a video queued while the lock is being released is still picked up.
        while any(v["status"] == "queued" for v in self.store.videos()):
            if not self._busy.acquire(blocking=False):
                return
            try:
                while (video := self.store.claim()) is not None:
                    self._process(video)
            finally:
                self._busy.release()

    def _process(self, video: dict[str, Any]) -> None:
        try:
            path, seconds = self._render(video)
        except sp.SocialError as exc:
            self.store.update(video["id"], status="failed", error=str(exc))
        except Exception as exc:  # Keep the queue moving and the status truthful.
            self.store.update(video["id"], status="failed", error=f"Lỗi không mong đợi: {type(exc).__name__}: {exc}"[:300])
        else:
            self.store.update(video["id"], status="ready", path=str(path), seconds=round(seconds, 1), error="")

    def _render(self, video: dict[str, Any]) -> tuple[Path, float]:
        ffmpeg = find_ffmpeg()
        if not ffmpeg:
            raise sp.SocialError("Chưa cài ffmpeg. Xem hướng dẫn ở tab Kết nối.")
        key = self._gemini_key()
        if not key:
            raise sp.SocialError("Chưa kết nối Gemini. Xem hướng dẫn ở tab Kết nối.")
        media = [Path(item) for item in video["media"]]
        missing = [item.name for item in media if not item.is_file()]
        if missing or not media:
            raise sp.SocialError(f"Không còn thấy file: {', '.join(missing) or 'ảnh/clip sản phẩm'}.")

        workdir = self.out_dir / video["id"]
        workdir.mkdir(parents=True, exist_ok=True)
        # Free voice work first, so a failure there never wastes a paid clip.
        voices = [self._voice(workdir, key, line, video["voice"]) for line in video["lines"]]
        clip = self._clip(workdir, video)

        segments: list[Path] = []
        total, media_index = 0.0, 0
        for index, (line, voice) in enumerate(zip(video["lines"], voices)):
            use_clip = clip is not None and index == 0
            visual = clip if use_clip else media[media_index % len(media)]
            media_index += not use_clip
            output = workdir / f"segment_{index}.mp4"
            total += render_segment(ffmpeg, visual, voice, line, output, ai_label=use_clip)
            segments.append(output)
        final = workdir / f"{video['id']}.mp4"
        join_segments(ffmpeg, segments, final)
        for leftover in (*segments, *workdir.glob("*.ass"), workdir / "segments.txt"):
            leftover.unlink(missing_ok=True)
        return final, total

    def _voice(self, workdir: Path, key: str, line: str, voice: str) -> Path:
        path = workdir / f"voice_{_digest(voice, line)}.wav"
        if not path.exists():
            _write_file(path, self.gemini.speak(key, line, voice))
        return path

    def _clip(self, workdir: Path, video: dict[str, Any]) -> Path | None:
        """Generate the paid opening clip once; retries reuse the saved file or running job."""
        engine = video["clip_engine"]
        if engine == "none":
            return None
        path = workdir / f"clip_{_digest(engine, video['clip_prompt'])}.mp4"
        if path.exists():
            return path
        price = CLIP_ENGINES[engine][1]
        spent = (self.store.get(video["id"]) or video)["cost"]
        if engine == "gemini":
            data = self.gemini.make_clip(self._gemini_key(), video["clip_prompt"])
            self.store.update(video["id"], cost=round(spent + price, 2))
        else:
            key = self._muse_key()
            if not key:
                raise sp.SocialError("Chưa kết nối Muse. Xem hướng dẫn ở tab Kết nối.")
            ticket = path.with_suffix(".job")
            if not ticket.exists():
                _write_file(ticket, self.muse.start(key, video["clip_prompt"]).encode())
                self.store.update(video["id"], cost=round(spent + price, 2))
            try:
                data = self.muse.finish(key, ticket.read_text())
            except ClipRejected:
                ticket.unlink()
                raise
            ticket.unlink()
        _write_file(path, data)
        return path


def post_text(video: dict[str, Any]) -> str:
    """Caption, AI note, affiliate link and its disclosure."""
    note = AI_VOICE_NOTE if video["clip_engine"] == "none" else AI_CLIP_NOTE
    return sp.compose_text(f"{video['caption']}\n\n{note}".strip(), video["link"])


def _digest(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:12]


def _write_file(path: Path, data: bytes) -> None:
    partial = path.with_name(path.name + ".part")
    partial.write_bytes(data)
    os.replace(partial, path)
