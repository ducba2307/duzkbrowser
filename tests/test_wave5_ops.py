"""Wave 5 tests: Chặng 1 (Discovery, fill_2fa, Bulk Proxy 1-1, IP Audit, Notifier),
Chặng 2 (CDP Auto-Publisher, Facebook Reels, Affiliate-in-Comment, 1-click Clipper Batch),
Chặng 3 (Operations Dashboard, Video Studio generateContent fallback & FFmpeg local slideshow).
"""

from __future__ import annotations

import json
import random
import shutil
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx

import account_discovery as ad
import creator_ops as ops
import dialogs_ops
import manager_core as core
import notifier
import video_studio as vs
import workflow_core as wf


class TestWave5OperationsCore(unittest.TestCase):
    def test_fb_title_noise_filter(self) -> None:
        noisy = [
            "Account settings | Meta",
            "Cài đặt tài khoản | Meta",
            "Discover | Facebook",
            "Friends | Facebook",
            "Lời mời kết bạn | Facebook",
            "Meta AI | Facebook",
            "Login with Facebook",
            "Hộp thoại đăng ký - Meta for Developers",
            "bàn phím cơ hà nội - Search Results | Facebook",
            "| Facebook",
            "Instagram | Facebook",
        ]
        for t in noisy:
            with self.subTest(title=t):
                self.assertEqual(ad._extract_fb_title_name(t), "")
        self.assertEqual(ad._extract_fb_title_name("(5) Thông Hin | Facebook"), "Thông Hin")

    def test_workflow_fill_2fa_action_uses_secret_and_hides_otp_from_logs(self) -> None:
        typed: list[tuple[str, str]] = []
        pressed: list[str] = []
        logs: list[str] = []

        class FakeKeyboard:
            def press(self, key: str) -> None:
                pressed.append(key)

        class FakePage:
            keyboard = FakeKeyboard()

            def click(self, sel: str) -> None:
                pass

            def type(self, sel: str, text: str, delay: float = 0) -> None:
                typed.append((sel, text))

        steps = [{"action": "fill_2fa", "selector": "#otp", "press_enter": True}]
        res = wf.execute_playwright_workflow(
            FakePage(),
            steps,
            on_log=logs.append,
            variables={"account_2fa_secret": "GEZDGNBVGY3TQOJQ"},
        )
        self.assertTrue(res["ok"])
        self.assertEqual(len(typed), 1)
        self.assertEqual(typed[0][0], "#otp")
        self.assertEqual(len(typed[0][1]), 6)
        self.assertTrue(typed[0][1].isdigit())
        self.assertEqual(pressed, ["Enter"])
        self.assertFalse(any("GEZDGNBVGY3TQOJQ" in ln or typed[0][1] in ln for ln in logs))

    def test_bulk_proxy_parse_assign_and_ip_isolation_audit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pstore = core.ProfileStore(root / "profiles.json")
            xstore = core.ProxyStore(root / "proxies.json")
            profs = pstore.create_many([{"name": "P1"}, {"name": "P2"}, {"name": "P3"}])

            audit_before = ops.audit_ip_isolation(pstore.profiles, xstore.proxies)
            self.assertEqual(audit_before["risk_level"], "high")
            self.assertEqual(audit_before["direct_count"], 3)

            raw_proxies = """
            # sample list
            1.1.1.1:8080:user1:pass1
            socks5://u2:p2@2.2.2.2:1080
            3.3.3.3:9000
            """
            res = core.bulk_assign_proxies(pstore, xstore, raw_proxies, strategy="one_to_one")
            self.assertTrue(res["ok"])
            self.assertEqual(res["imported"], 3)
            self.assertEqual(res["assigned"], 3)
            self.assertEqual(len({p["proxy_id"] for p in pstore.profiles}), 3)

            audit_after = ops.audit_ip_isolation(pstore.profiles, xstore.proxies)
            self.assertEqual(audit_after["risk_level"], "ok")
            self.assertEqual(audit_after["direct_count"], 0)
            self.assertEqual(audit_after["proxied_count"], 3)
            self.assertEqual(len(profs), 3)

    def test_notifier_config_encryption_and_dispatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "notification_config.json"
            store = notifier.NotificationConfigStore(cfg_path)
            store.save(
                {
                    "enabled": True,
                    "telegram_enabled": True,
                    "telegram_bot_token": "123456:ABC-DEF-SECRET",
                    "telegram_chat_id": "-100999",
                    "webhook_enabled": True,
                    "webhook_url": "https://hooks.example.com/duzk",
                    "notify_on_warmup": True,
                    "notify_on_campaign": False,
                }
            )
            disk_txt = cfg_path.read_text(encoding="utf-8")
            # DPAPI encrypts secrets on Windows
            self.assertNotIn("123456:ABC-DEF-SECRET", disk_txt)
            loaded = store.load(decrypt=True)
            self.assertEqual(loaded["telegram_bot_token"], "123456:ABC-DEF-SECRET")

            skipped = notifier.notify_event("campaign", "Test", "Body", config_store=store)
            self.assertTrue(skipped["skipped"])

            posted: list[tuple[str, dict]] = []

            def fake_post(url: str, payload: dict, timeout: float = 8.0):
                posted.append((url, payload))
                return True, "HTTP 200"

            with patch.object(notifier, "_post_json", side_effect=fake_post):
                sent = notifier.notify_event("warmup", "Warmup Done", "12/12 OK", level="success", config_store=store)
            self.assertTrue(sent["ok"])
            self.assertEqual(len(posted), 2)
            self.assertIn("api.telegram.org/bot123456:ABC-DEF-SECRET/sendMessage", posted[0][0])
            self.assertEqual(posted[1][0], "https://hooks.example.com/duzk")

    def test_affiliate_in_comment_and_facebook_reels_and_1click_batch(self) -> None:
        self.assertIn("Facebook Reels", ops.PUBLISHER_DESTINATIONS)
        pkg = ops.build_publish_package(
            {"id": "p1", "name": "Profile 01"},
            platform="Facebook Reels",
            caption_template="Review siêu nhanh!",
            affiliate_base_url="https://shope.ee/deal123",
            hashtags="#reels #deal",
            affiliate_in_comment=True,
            rng=random.Random(7),
        )
        self.assertEqual(pkg["platform"], "Facebook Reels")
        self.assertNotIn("shope.ee", pkg["caption"])
        self.assertIn("shope.ee/deal123", pkg["first_comment"])
        self.assertIn("sub_id=profile-01", pkg["first_comment"])

        batch = ops.build_affiliate_campaign_batch(
            {"name": "Tai nghe Bluetooth", "base_url": "https://shope.ee/earbuds"},
            [{"id": "p1", "name": "Nick A"}, {"id": "p2", "name": "Nick B"}],
            platform="Facebook",
            affiliate_in_comment=True,
            rng=random.Random(11),
        )
        self.assertEqual(len(batch), 2)
        self.assertIn("sub_id=nick-a", batch[0]["first_comment"])
        self.assertIn("sub_id=nick-b", batch[1]["first_comment"])

    def test_video_studio_generate_content_fallback_and_local_slideshow(self) -> None:
        seen_urls: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            seen_urls.append(str(req.url))
            if "/interactions" in str(req.url):
                return httpx.Response(404, json={"error": {"message": "Model not found"}})
            payload = {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {
                                            "scripts": [
                                                {
                                                    "angle": "Mẹo nhanh",
                                                    "lines": ["Câu 1", "Câu 2"],
                                                    "caption": "Cap hay",
                                                    "clip_prompt": "desk setup",
                                                }
                                            ]
                                        }
                                    )
                                }
                            ]
                        }
                    }
                ]
            }
            return httpx.Response(200, json=payload)

        client = vs.GeminiClient(http=httpx.Client(transport=httpx.MockTransport(handler)))
        scripts = client.write_scripts("KEY", {"name": "Đèn bàn", "facts": "LED chống cận"}, 1)
        self.assertEqual(len(scripts), 1)
        self.assertEqual(scripts[0]["angle"], "Mẹo nhanh")
        self.assertTrue(any(":generateContent" in u for u in seen_urls))

        models = vs.resolve_gemini_models()
        self.assertIn("fallback_text", models)

        # Test local FFmpeg slideshow if ffmpeg is installed
        if shutil.which("ffmpeg"):
            with tempfile.TemporaryDirectory() as tmp:
                # Generate a tiny valid 64x64 PNG using ffmpeg itself
                img = Path(tmp) / "p1.png"
                import subprocess

                subprocess.run(
                    [shutil.which("ffmpeg"), "-y", "-f", "lavfi", "-i", "color=c=blue:s=64x64:d=0.1", "-frames:v", "1", str(img)],
                    capture_output=True,
                    check=True,
                )
                out_mp4 = Path(tmp) / "out.mp4"
                rendered = vs.render_local_slideshow([img], out_mp4, seconds_per_image=1.0)
                self.assertTrue(rendered.is_file())
                self.assertGreater(rendered.stat().st_size, 1000)


class TestWave5OpsDialogs(unittest.TestCase):
    def setUp(self) -> None:
        try:
            self.root = tk.Tk()
            self.root.withdraw()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")

    def tearDown(self) -> None:
        if getattr(self, "root", None) is not None:
            try:
                self.root.destroy()
            except tk.TclError:
                pass

    def test_ops_dashboard_bulk_proxy_and_notify_dialogs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            pstore = core.ProfileStore(tpath / "profiles.json")
            xstore = core.ProxyStore(tpath / "proxies.json")
            pstore.create_many([{"name": "Profile 01", "account_status": "Live"}, {"name": "Profile 02"}])
            with patch.object(core, "DATA_ROOT", tpath):
                dash = dialogs_ops.OperationsDashboardDialog(self.root, pstore, xstore)
                try:
                    ov = dash.refresh()
                    self.assertEqual(ov["total_profiles"], 2)
                    self.assertEqual(ov["live_accounts"], 1)
                    self.assertEqual(ov["ip_audit"]["risk_level"], "high")
                finally:
                    dash.destroy()

                ndlg = dialogs_ops.NotificationSettingsDialog(self.root, notifier.NotificationConfigStore(tpath / "n.json"))
                try:
                    ndlg.enabled_var.set(True)
                    ndlg.tg_enabled_var.set(True)
                    ndlg.tg_token_var.set("999:tok")
                    ndlg.tg_chat_var.set("12345")
                    saved = ndlg._save()
                    self.assertTrue(saved["enabled"])
                finally:
                    ndlg.destroy()

                bdlg = dialogs_ops.BulkProxyAssignDialog(self.root, pstore, xstore)
                try:
                    bdlg.text_box.insert("1.0", "1.2.3.4:8080\n5.6.7.8:8080")
                    with patch.object(dialogs_ops.messagebox, "showinfo"):
                        res = bdlg._apply()
                    self.assertEqual(res["assigned"], 2)
                finally:
                    bdlg.destroy()


if __name__ == "__main__":
    unittest.main()
