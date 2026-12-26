from __future__ import annotations

import base64
import io
import json
import shutil
import subprocess
import tempfile
import unittest
import wave
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import httpx

import media_storage
import social_publish as sp
import video_studio as vs

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")


def _wav(seconds: float = 0.6) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as fh:
        fh.setnchannels(1)
        fh.setsampwidth(2)
        fh.setframerate(24000)
        fh.writeframes(b"\x00\x10" * int(24000 * seconds))
    return out.getvalue()


def _http(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _reply(kind: str, **content) -> httpx.Response:
    return httpx.Response(200, json={"steps": [{"type": "model_output", "content": [{"type": kind, **content}]}]})


SCRIPT = {"angle": "Mẹo", "lines": ["Bếp bám dầu mỡ mãi không sạch?", "Đây là cách lau nhanh."], "caption": "c", "clip_prompt": "a greasy kitchen"}


def _product(media: list[str], engine: str = "none") -> dict:
    return {"name": "Khăn lau", "facts": "Sợi tre", "media": media, "voice": "Kore", "clip_engine": engine}


class FakeGemini:
    def __init__(self) -> None:
        self.spoken = 0

    def speak(self, _key: str, _text: str, _voice: str) -> bytes:
        self.spoken += 1
        return _wav()


class ClientTests(unittest.TestCase):
    def test_scripts_are_parsed_and_key_stays_in_header(self) -> None:
        seen: list[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            seen.append(req)
            return _reply("text", text=json.dumps({"scripts": [SCRIPT, {**SCRIPT, "lines": [" "]}]}))

        scripts = vs.GeminiClient(http=_http(handler)).write_scripts("KEY", _product(["a.jpg"]), 5)
        self.assertEqual([s["angle"] for s in scripts], ["Mẹo"])
        self.assertEqual(seen[0].headers["x-goog-api-key"], "KEY")
        self.assertNotIn("KEY", str(seen[0].url))

    def test_blocked_output_is_reported(self) -> None:
        client = vs.GeminiClient(http=_http(lambda _r: httpx.Response(200, json={"steps": []})))
        with self.assertRaises(sp.SocialError):
            client.make_clip("k", "x")

    def test_voice_audio_is_decoded(self) -> None:
        client = vs.GeminiClient(http=_http(lambda _r: _reply("audio", data=base64.b64encode(b"wav").decode())))
        self.assertEqual(client.speak("k", "chào", "Kore"), b"wav")

    def test_muse_polls_until_done(self) -> None:
        states = iter([{"status": "queued", "error": None}, {"status": "completed", "error": None}])

        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path.endswith("/content"):
                return httpx.Response(200, content=b"mp4")
            return httpx.Response(200, json=next(states))

        client = vs.MuseVideoClient(http=_http(handler), sleep=lambda _s: None)
        self.assertEqual(client.finish("k", "job"), b"mp4")

    def test_muse_failed_job_is_distinct_from_network_trouble(self) -> None:
        failed = {"status": "failed", "error": {"message": "blocked"}}
        client = vs.MuseVideoClient(http=_http(lambda _r: httpx.Response(200, json=failed)), sleep=lambda _s: None)
        with self.assertRaises(vs.ClipRejected):
            client.finish("k", "job")
        client = vs.MuseVideoClient(http=_http(lambda _r: httpx.Response(503, json={})), sleep=lambda _s: None)
        with self.assertRaises(sp.SocialError) as ctx:
            client.finish("k", "job")
        self.assertNotIsInstance(ctx.exception, vs.ClipRejected)


class StorageTests(unittest.TestCase):
    def test_presign_matches_the_aws_reference_example(self) -> None:
        url = media_storage.presign_url(
            "GET",
            "examplebucket.s3.amazonaws.com",
            "/test.txt",
            access_key="AKIAIOSFODNN7EXAMPLE",
            secret_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
            expires=86400,
            region="us-east-1",
            now=datetime(2013, 5, 24, tzinfo=timezone.utc),
        )
        self.assertTrue(url.endswith("aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404"), url)

    def test_upload_returns_public_link_and_explains_denial(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "a.mp4"
            clip.write_bytes(b"data")
            ok = media_storage.R2Storage("acc", "k", "s", "b", http=_http(lambda _r: httpx.Response(200)))
            self.assertTrue(sp.is_public_https(ok.upload(clip)))
            denied = media_storage.R2Storage("acc", "k", "s", "b", http=_http(lambda _r: httpx.Response(403)))
            with self.assertRaises(sp.SocialError):
                denied.upload(clip)


class ReportTests(unittest.TestCase):
    def test_money_formats(self) -> None:
        for text, value in {
            "₫12.500": 12500, "12.50": 12.5, "1.234.567": 1234567, "1,234.5": 1234.5, "1.234,56": 1234.56, "": 0, "-": 0,
        }.items():
            self.assertEqual(vs.parse_money(text), value, text)

    def test_orders_match_by_code_and_skip_cancelled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = vs.VideoStore(Path(tmp) / "v.json")
            store.add(_product(["a.jpg"]), SCRIPT, lambda code: f"https://s.vn/?sub_id={code}")
            code = store.videos()[0]["id"]
            report = (
                "Mã đơn hàng,Trạng thái,Hoa hồng,Sub_id1\n"
                f"A1,Hoàn thành,12.500,{code}\nA1,Hoàn thành,2.500,{code}\n"
                f"A2,Đã hủy,9.000,{code}\nA3,Hoàn thành,5.000,khac\n"
            ).encode("utf-8-sig")
            self.assertEqual(store.import_orders(report), 2)
            store.import_orders(report)
            row = store.results()[0]
            self.assertEqual((row["orders"], row["commission"]), (1, 15000))

    def test_wrong_report_is_refused(self) -> None:
        with self.assertRaises(sp.SocialError):
            vs.read_order_report(b"Ngay,Luot click\n1,2\n", set())


class RenderTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "thư mục có dấu"
        self.folder.mkdir()

    def _service(self, engine: str = "none", gemini=None, muse=None) -> vs.VideoService:
        photo = self.folder / "ảnh 1.jpg"
        photo.write_bytes(b"x")
        store = vs.VideoStore(self.folder / "v.json")
        store.add(_product([str(photo)], engine), SCRIPT, lambda c: c)
        store.update(store.videos()[0]["id"], status="queued")
        return vs.VideoService(store, self.folder / "out", lambda: "k", lambda: "m", gemini or FakeGemini(), muse)

    def test_subtitles_cover_the_line_and_escape_markup(self) -> None:
        text = vs.build_subtitles("Một {hai} ba " * 12, 4.0, ai_label=True)
        self.assertNotIn("{", text.split("[Events]")[1])
        self.assertIn("0:00:04.00", text)
        self.assertIn("Cảnh minh họa tạo bằng AI", text)

    def test_paid_clip_is_not_bought_twice_after_a_failure(self) -> None:
        gemini = FakeGemini()
        gemini.make_clip = mock.Mock(return_value=b"mp4")
        service = self._service("gemini", gemini)
        with (
            mock.patch.object(vs, "find_ffmpeg", return_value="ffmpeg"),
            mock.patch.object(vs, "render_segment", side_effect=sp.SocialError("lỗi")),
        ):
            service.run_once()
            video = service.store.videos()[0]
            self.assertEqual((video["status"], video["cost"]), ("failed", 0.35))
            service.store.update(video["id"], status="queued")
            service.run_once()
        gemini.make_clip.assert_called_once()
        self.assertEqual(gemini.spoken, 2)
        self.assertEqual(service.store.videos()[0]["cost"], 0.35)

    def test_muse_job_is_resumed_after_network_trouble(self) -> None:
        muse = mock.Mock()
        muse.start.return_value = "job1"
        muse.finish.side_effect = [sp.SocialError("mạng"), sp.SocialError("mạng")]
        service = self._service("muse", muse=muse)
        with mock.patch.object(vs, "find_ffmpeg", return_value="ffmpeg"):
            service.run_once()
            service.store.update(service.store.videos()[0]["id"], status="queued")
            service.run_once()
        muse.start.assert_called_once()

    def test_restart_does_not_resume_paid_work(self) -> None:
        service = self._service()
        self.assertEqual(vs.VideoStore(service.store.path).videos()[0]["status"], "failed")

    @unittest.skipUnless(FFMPEG and FFPROBE, "needs ffmpeg")
    def test_real_render(self) -> None:
        photo, wide, clip = self.folder / "ảnh 1.jpg", self.folder / "it's wide.mp4", self.folder / "clip.mp4"
        for target, size, extra in ((photo, "801x600", ["-frames:v", "1"]), (wide, "640x360", ["-t", "0.4"]), (clip, "720x1280", ["-t", "2"])):
            subprocess.run(
                [FFMPEG, "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=24", *extra, str(target)],
                check=True,
            )
        gemini = FakeGemini()
        gemini.make_clip = lambda _k, _p: clip.read_bytes()
        store = vs.VideoStore(self.folder / "v.json")
        script = {**SCRIPT, "lines": [*SCRIPT["lines"], "Câu cuối cùng."]}
        store.add(_product([str(photo), str(wide)], "gemini"), script, lambda c: c)
        store.update(store.videos()[0]["id"], status="queued")
        vs.VideoService(store, self.folder / "out", lambda: "k", lambda: "", gemini).run_once()
        video = store.videos()[0]
        self.assertEqual(video["error"], "")
        probe = json.loads(
            subprocess.run(
                [FFPROBE, "-v", "error", "-show_streams", "-show_format", "-of", "json", video["path"]],
                check=True,
                capture_output=True,
            ).stdout
        )
        streams = {s["codec_type"]: s for s in probe["streams"]}
        self.assertEqual((streams["video"]["width"], streams["video"]["height"]), (1080, 1920))
        self.assertEqual((streams["video"]["codec_name"], streams["audio"]["codec_name"]), ("h264", "aac"))
        self.assertAlmostEqual(float(probe["format"]["duration"]), 2.7, delta=0.25)

    def test_join_segments_falls_back_when_loudnorm_fails(self) -> None:
        seg1, seg2, out = self.folder / "s1.mp4", self.folder / "s2.mp4", self.folder / "out.mp4"
        seen_cmds: list[list[str]] = []

        def fake_run(_ffmpeg: str, args: list[str], cwd: Path) -> None:
            seen_cmds.append(list(args))
            if any("loudnorm=" in a for a in args):
                raise sp.SocialError("Input contains (near) NaN/+-Inf")
            (cwd / "joining.mp4").write_bytes(b"OK-MP4")

        with mock.patch.object(vs, "_run_ffmpeg", side_effect=fake_run):
            vs.join_segments("ffmpeg", [seg1, seg2], out)
        self.assertTrue(out.is_file())
        self.assertEqual(out.read_bytes(), b"OK-MP4")
        self.assertEqual(len(seen_cmds), 2)
        self.assertTrue(any("dynaudnorm=" in a for a in seen_cmds[1]))


if __name__ == "__main__":
    unittest.main()
