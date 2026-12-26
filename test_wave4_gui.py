"""Wave 4 GUI & Integration tests:
- CampaignStore persistence for min_interval_seconds & max_daily_posts
- LocalAPIDialog Streamable HTTP /mcp display + JSON config generator
- StickyProxyDialog builder -> normalized ProxyStore record
- ContentAffiliateDialog rate-limit fields + yt-dlp hook
- SafeWorkflowDialog Wave 3 action hints & macro inserter
"""

from __future__ import annotations

from pathlib import Path
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

import app
import creator_ops
import dialogs_creator
import dialogs_integrations
import manager_core as core


class BaseTkWave4Test(unittest.TestCase):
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


class TestCampaignRateLimitPersistence(unittest.TestCase):
    def test_campaign_store_persists_rate_limit_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = creator_ops.CampaignStore(Path(tmp) / "campaigns.json")
            saved = store.upsert(
                {
                    "name": "Safe Seeding",
                    "platform": "TikTok",
                    "target_urls": ["https://tiktok.com/@a/video/1"],
                    "caption_template": "Hay qua!",
                    "min_interval_seconds": 180,
                    "max_daily_posts": 12,
                }
            )
            self.assertEqual(saved["min_interval_seconds"], 180)
            self.assertEqual(saved["max_daily_posts"], 12)

            reloaded = creator_ops.CampaignStore(Path(tmp) / "campaigns.json")
            got = reloaded.get(saved["id"])
            self.assertIsNotNone(got)
            assert got is not None
            self.assertEqual(got["min_interval_seconds"], 180)
            self.assertEqual(got["max_daily_posts"], 12)


class TestWave4GuiDialogs(BaseTkWave4Test):
    def test_local_api_dialog_streamable_http_mcp_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(core, "DATA_ROOT", Path(tmp)):
                dlg = dialogs_integrations.LocalAPIDialog(
                    self.root,
                    lambda: None,
                    lambda _port: 19995,
                    lambda: None,
                )
                try:
                    self.assertTrue(dlg.mcp_http_url_var.get().endswith("/mcp"))
                    http_cfg = dlg._build_mcp_http_config()
                    entry = http_cfg["mcpServers"]["duzkbrowser-http"]
                    self.assertEqual(entry["type"], "http")
                    self.assertTrue(entry["url"].endswith("/mcp"))
                finally:
                    dlg.destroy()

    def test_sticky_proxy_dialog_builds_normalized_proxy_record(self) -> None:
        dlg = app.StickyProxyDialog(self.root)
        try:
            dlg.provider_var.set("decodo")
            dlg.protocol_var.set("socks5")
            dlg.host_var.set("gate.decodo.com")
            dlg.port_var.set("10001")
            dlg.base_user_var.set("teamA")
            dlg.pass_var.set("pw123")
            dlg.country_var.set("vn")
            dlg.city_var.set("hanoi")
            dlg.session_var.set("p01")
            dlg.ttl_var.set("45")
            dlg._build_and_save()
            self.assertIsNotNone(dlg.result)
            assert dlg.result is not None
            self.assertEqual(dlg.result["proxy_server"], "socks5://gate.decodo.com:10001")
            self.assertEqual(
                dlg.result["proxy_username"],
                "user-teama-country-vn-city-hanoi-session-p01-sessionduration-45",
            )
            self.assertEqual(core.unprotect_secret(dlg.result["proxy_password"]), "pw123")
        finally:
            try:
                dlg.destroy()
            except tk.TclError:
                pass

    def test_content_affiliate_dialog_saves_cooldown_and_daily_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(core, "DATA_ROOT", Path(tmp)):
                dlg = dialogs_creator.ContentAffiliateDialog(
                    self.root,
                    [{"id": "p1", "name": "Profile 01", "platform": "Facebook"}],
                )
                try:
                    dlg.camp_name_var.set("Camp Rate Limit GUI")
                    dlg.camp_platform_var.set("Facebook")
                    dlg.camp_cooldown_var.set("90")
                    dlg.camp_daily_limit_var.set("8")
                    dlg.camp_urls_text.insert("1.0", "https://fb.com/post/123")
                    dlg.camp_caption_text.insert("1.0", "Comment seed")
                    saved = dlg._save_campaign()
                    self.assertIsNotNone(saved)
                    assert saved is not None
                    self.assertEqual(saved["min_interval_seconds"], 90)
                    self.assertEqual(saved["max_daily_posts"], 8)
                    self.assertTrue(hasattr(dlg, "_download_ytdlp_media"))
                finally:
                    dlg.destroy()

    def test_safe_workflow_dialog_has_wave3_hints_and_macro_hook(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(core, "DATA_ROOT", Path(tmp)):
                dlg = app.SafeWorkflowDialog(self.root, "Profile 01")
                try:
                    for action in ("select_option", "upload_file", "wait_for_network_idle", "switch_tab", "extract_schema", "assert_health", "if_url_contains", "retry"):
                        self.assertIn(action, dlg._ACTION_HINTS)
                    self.assertTrue(hasattr(dlg, "_insert_search_macro"))
                finally:
                    dlg.destroy()

    def test_2fa_authenticator_dialog_and_profile_tab4_upgrade(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            store = core.ProfileStore(tpath / "profiles.json")
            p1 = store.create_many([{"name": "FB Profile 01", "platform": "Facebook"}])[0]
            with (
                patch.object(core, "DATA_ROOT", tpath),
                patch.object(app.ProfileDialog, "_check_uniqueness"),
                patch.object(app.ProfileDialog, "wait_visibility"),
                patch.object(app.ProfileDialog, "_center"),
                patch.object(app.messagebox, "showerror"),
                patch.object(app.messagebox, "showwarning"),
            ):
                auth_dlg = app.AuthenticatorDialog(self.root, store)
                try:
                    auth_dlg.input_var.set("jbsw y3dp-ehpk 3pxp")
                    self.assertNotIn("Không hợp lệ", auth_dlg.live_otp_var.get())
                    self.assertIn("Còn", auth_dlg.live_rem_var.get())

                    auth_dlg.input_var.set("otpauth://totp/FB:acc@demo.com?secret=GEZDGNBVGY3TQOJQ&issuer=Facebook")
                    auth_dlg.select_profile_id(p1["id"])
                    auth_dlg._save_to_profile()
                    saved_p1 = store.get(p1["id"])
                    assert saved_p1 is not None
                    self.assertEqual(saved_p1["account_email"], "acc@demo.com")
                    self.assertTrue(bool(saved_p1["account_2fa_secret"]))
                    self.assertIn(p1["id"], auth_dlg.tree.get_children())
                finally:
                    auth_dlg.destroy()

                p_store = core.ProxyStore(tpath / "proxies.json")
                pdlg = app.ProfileDialog(self.root, p_store, profile=store.get(p1["id"]))
                try:
                    pdlg.quick_account_paste_var.set("1000999|Pass123!|JBSWY3DPEHPK3PXP")
                    pdlg._apply_quick_account_paste()
                    self.assertEqual(pdlg.account_username_var.get(), "1000999")
                    self.assertEqual(pdlg.account_2fa_secret_var.get(), "JBSWY3DPEHPK3PXP")
                    self.assertIn("OTP trực tiếp:", pdlg.otp_preview_var.get())
                finally:
                    pdlg.destroy()


if __name__ == "__main__":
    unittest.main()
