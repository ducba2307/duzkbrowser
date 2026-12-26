from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import httpx

import social_publish as sp


def _client(handler) -> tuple[sp.MetaClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def _record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    http = httpx.Client(transport=httpx.MockTransport(_record))
    return sp.MetaClient(http=http, sleep=lambda _s: None), seen


def _store(folder: str) -> sp.SocialStore:
    return sp.SocialStore(Path(folder) / "social.json", lambda s: s[::-1], lambda s: s[::-1])


def _account(platform: str) -> dict:
    return {"platform": platform, "account_id": "77", "name": "Shop", "token": "SECRET-TOKEN"}


class PublishTests(unittest.TestCase):
    def test_threads_waits_for_container_then_publishes(self) -> None:
        statuses = iter(["IN_PROGRESS", "FINISHED"])

        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path.endswith("/threads"):
                return httpx.Response(200, json={"id": "c1"})
            if req.url.path.endswith("/c1"):
                return httpx.Response(200, json={"status": next(statuses)})
            return httpx.Response(200, json={"id": "post9"})

        client, seen = _client(handler)
        result = client.publish(_account("threads"), {"text": "xin chào", "made_with_ai": True})
        self.assertEqual(result, "post9")
        self.assertIn(b"is_made_with_ai=true", seen[0].content)
        self.assertEqual(seen[-1].url.path, "/v1.0/77/threads_publish")
        self.assertTrue(all("SECRET" not in str(r.url) for r in seen))

    def test_facebook_link_and_photo_endpoints(self) -> None:
        client, seen = _client(lambda _r: httpx.Response(200, json={"id": "1", "post_id": "77_1"}))
        client.publish(_account("facebook"), {"text": "a", "link": "https://shop.vn/x"})
        client.publish(
            _account("facebook"), {"text": "a", "media_url": "https://cdn.vn/a.jpg", "media_type": "image"}
        )
        self.assertEqual([r.url.path for r in seen], ["/v27.0/77/feed", "/v27.0/77/photos"])

    def test_facebook_video_uses_file_url(self) -> None:
        client, seen = _client(lambda _r: httpx.Response(200, json={"id": "v1"}))
        post = {"text": "a", "media_url": "https://cdn.vn/a.mp4", "media_type": "video"}
        self.assertEqual(client.publish(_account("facebook"), post), "v1")
        self.assertEqual(seen[0].url.path, "/v27.0/77/videos")
        self.assertIn(b"file_url=", seen[0].content)

    def test_instagram_video_is_a_reel(self) -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"id": "c1", "status_code": "FINISHED"})

        client, seen = _client(handler)
        client.publish(
            _account("instagram"), {"text": "a", "media_url": "https://cdn.vn/a.mp4", "media_type": "video"}
        )
        self.assertIn(b"media_type=REELS", seen[0].content)

    def test_errors_never_show_the_token(self) -> None:
        client, _ = _client(lambda _r: httpx.Response(400, json={"error": {"message": "bad SECRET-TOKEN"}}))
        with self.assertRaises(sp.SocialError) as ctx:
            client.publish(_account("facebook"), {"text": "a"})
        self.assertEqual(str(ctx.exception), "bad ***")
        self.assertFalse(ctx.exception.uncertain)

    def test_validation(self) -> None:
        for args in (
            ("instagram", "a"),
            ("threads", "a" * 501),
            ("threads", " ".join(f"https://a.vn/{i}" for i in range(6))),
            ("facebook", "a", "http://cdn.vn/a.jpg", "image"),
            ("facebook", "a", "https://localhost/a.jpg", "image"),
            ("facebook", ""),
        ):
            with self.subTest(args=args[:1]), self.assertRaises(sp.SocialError):
                sp.validate_post(*args)
        sp.validate_post("threads", "ắ" * 500)

    def test_affiliate_link_always_carries_disclosure(self) -> None:
        text = sp.compose_text("Hay lắm", "https://shop.vn/x")
        self.assertIn("https://shop.vn/x", text)
        self.assertIn(sp.AFFILIATE_DISCLOSURE, text)
        self.assertEqual(sp.compose_text(text, "https://shop.vn/x"), text)


class ConnectTests(unittest.TestCase):
    def test_facebook_keeps_only_publishable_pages(self) -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path.endswith("/oauth/access_token"):
                return httpx.Response(200, json={"access_token": "LONG"})
            self.assertEqual(req.headers["authorization"], "Bearer LONG")
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "1", "name": "A", "access_token": "pa", "tasks": ["CREATE_CONTENT"]},
                        {"id": "2", "name": "B", "access_token": "pb", "tasks": ["ANALYZE"]},
                    ]
                },
            )

        client, _ = _client(handler)
        self.assertEqual([p["name"] for p in client.facebook_pages("i", "s", "t")], ["A"])

    def test_threads_oauth_rejects_foreign_state(self) -> None:
        client, seen = _client(lambda _r: httpx.Response(200, json={}))
        with self.assertRaises(sp.SocialError):
            client.threads_account("i", "s", "https://a.vn/", "https://a.vn/?code=x&state=other", "mine")
        self.assertEqual(seen, [])

    def test_threads_oauth_success(self) -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            if req.method == "POST":
                return httpx.Response(200, json={"access_token": "short"})
            if req.url.path == "/access_token":
                return httpx.Response(200, json={"access_token": "long"})
            return httpx.Response(200, json={"id": "5", "username": "shop"})

        client, _ = _client(handler)
        acc = client.threads_account("i", "s", "https://a.vn/", "https://a.vn/?code=x&state=m#_", "m")
        self.assertEqual((acc["name"], acc["token"]), ("@shop", "long"))

    def test_muse_caption(self) -> None:
        client, seen = _client(
            lambda _r: httpx.Response(200, json={"choices": [{"message": {"content": " Bài viết "}}]})
        )
        self.assertEqual(client.write_caption("k", "muse-spark-1.3", "Áo thun cotton", "threads"), "Bài viết")
        self.assertEqual(str(seen[0].url), "https://api.meta.ai/v1/chat/completions")
        self.assertEqual(json.loads(seen[0].content)["model"], "muse-spark-1.3")


class QueueTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = tmp.name
        self.store = _store(self.folder)
        self.store.save_account(_account("facebook"))
        self.post = {"account_key": "facebook:77", "text": "a"}

    def _run(self, handler) -> list[httpx.Request]:
        client, seen = _client(handler)
        sp.SocialService(self.store, client).run_once()
        return seen

    def test_token_is_encrypted_and_not_listed(self) -> None:
        self.assertNotIn("SECRET-TOKEN", self.store.path.read_text(encoding="utf-8"))
        self.assertNotIn("token", self.store.accounts()[0])
        self.assertEqual(self.store.account_with_token("facebook:77")["token"], "SECRET-TOKEN")

    def test_only_due_posts_are_sent_once(self) -> None:
        self.store.add_post(self.post)
        self.store.add_post(self.post, datetime.now() + timedelta(hours=1))
        ok = lambda _r: httpx.Response(200, json={"id": "9"})  # noqa: E731
        self.assertEqual(len(self._run(ok)), 1)
        self.assertEqual(len(self._run(ok)), 0)
        self.assertEqual([p["status"] for p in self.store.posts()], ["published", "scheduled"])

    def test_local_file_is_uploaded_before_publishing(self) -> None:
        clip = Path(self.folder) / "a.mp4"
        clip.write_bytes(b"x")
        client, seen = _client(lambda _r: httpx.Response(200, json={"id": "9"}))
        self.store.add_post({**self.post, "media_path": str(clip), "media_type": "video"})
        sp.SocialService(self.store, client, upload=lambda p: "https://r2.vn/a.mp4").run_once()
        self.assertEqual(self.store.posts()[0]["status"], "published")
        self.assertIn(b"r2.vn", seen[0].content)

    def test_local_file_without_storage_fails_clearly(self) -> None:
        clip = Path(self.folder) / "a.mp4"
        clip.write_bytes(b"x")
        self.store.add_post({**self.post, "media_path": str(clip), "media_type": "video"})
        self.assertEqual(self._run(lambda _r: httpx.Response(200, json={})), [])
        self.assertIn("R2", self.store.posts()[0]["error"])

    def test_credentials_are_encrypted_and_removable(self) -> None:
        self.store.set_credential("gemini", {"api_key": "KEY-123"})
        self.assertNotIn("KEY-123", self.store.path.read_text(encoding="utf-8"))
        self.assertEqual(_store(self.folder).credential("gemini"), {"api_key": "KEY-123"})
        self.store.clear_credential("gemini")
        self.assertFalse(self.store.has_credential("gemini"))

    def test_lost_reply_is_uncertain_and_not_retried(self) -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow", request=req)

        self.store.add_post(self.post)
        self._run(handler)
        self.assertEqual(self.store.posts()[0]["status"], "uncertain")
        self.assertEqual(len(self._run(handler)), 0)

    def test_connection_failure_is_a_plain_failure(self) -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("down", request=req)

        self.store.add_post(self.post)
        self._run(handler)
        self.assertEqual(self.store.posts()[0]["status"], "failed")

    def test_long_overdue_post_is_not_sent(self) -> None:
        self.store.add_post(self.post, datetime.now() - timedelta(days=2))
        self.assertEqual(self._run(lambda _r: httpx.Response(200, json={"id": "9"})), [])
        self.assertEqual(self.store.posts()[0]["status"], "missed")

    def test_restart_during_publish_needs_a_check(self) -> None:
        self.store.add_post(self.post)
        self.store.claim_due()
        self.assertEqual(_store(self.folder).posts()[0]["status"], "uncertain")


if __name__ == "__main__":
    unittest.main()
