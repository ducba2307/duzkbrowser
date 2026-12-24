"""Unit tests for account_discovery.py."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import account_discovery as ad


def _create_mock_profile(root: Path) -> None:
    default_dir = root / "Default"
    net_dir = default_dir / "Network"
    net_dir.mkdir(parents=True)

    # Cookies DB (non-secret public c_user + presence cookies)
    con_c = sqlite3.connect(str(net_dir / "Cookies"))
    con_c.execute(
        "CREATE TABLE cookies (host_key TEXT, name TEXT, value TEXT, encrypted_value BLOB)"
    )
    con_c.executemany(
        "INSERT INTO cookies VALUES (?, ?, ?, ?)",
        [
            (".facebook.com", "c_user", "1000123456789", b""),
            (".facebook.com", "xs", "", b"encrypted_xs"),
            (".tiktok.com", "sessionid", "", b"encrypted_tt"),
            (".google.com", "SID", "", b"encrypted_sid"),
        ],
    )
    con_c.commit()
    con_c.close()

    # History DB (Gmail title, TikTok @handle, FB profile name)
    con_h = sqlite3.connect(str(default_dir / "History"))
    con_h.execute("CREATE TABLE urls (url TEXT, title TEXT, visit_count INTEGER, last_visit_time INTEGER)")
    con_h.executemany(
        "INSERT INTO urls VALUES (?, ?, ?, ?)",
        [
            ("https://mail.google.com/mail/u/0/#inbox", "Hộp thư đến (3) - creator.vn@gmail.com - Gmail", 5, 100),
            ("https://www.tiktok.com/@shop_affiliate99/video/123", "TikTok video", 4, 90),
            ("https://www.facebook.com/me", "(2) Minh Anh | Facebook", 3, 80),
        ],
    )
    con_h.commit()
    con_h.close()

    # Login Data (username_value only)
    con_l = sqlite3.connect(str(default_dir / "Login Data"))
    con_l.execute("CREATE TABLE logins (origin_url TEXT, username_value TEXT, password_value BLOB)")
    con_l.execute("INSERT INTO logins VALUES (?, ?, ?)", ("https://affiliate.shopee.vn/", "shopee_user_01", b"secret"))
    con_l.commit()
    con_l.close()


class TestAccountDiscovery(unittest.TestCase):
    def test_scan_missing_profile_dir_returns_empty_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            res = ad.scan_profile_accounts(Path(tmp) / "missing")
            self.assertEqual(res["detected_accounts"], {})
            self.assertEqual(res["detected_summary"], "Chưa phát hiện")

    def test_scan_extracts_fb_uid_tiktok_handle_gmail_and_login_username(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "p1"
            _create_mock_profile(pdir)
            res = ad.scan_profile_accounts(pdir, profile={"name": "Profile 01"})
            acc = res["detected_accounts"]

            self.assertTrue(acc["facebook"]["logged_in"])
            self.assertEqual(acc["facebook"]["uid"], "1000123456789")
            self.assertEqual(acc["facebook"]["identifier"], "Minh Anh")
            self.assertEqual(acc["tiktok"]["identifier"], "@shop_affiliate99")
            self.assertEqual(acc["google"]["identifier"], "creator.vn@gmail.com")
            self.assertEqual(acc["shopee"]["identifier"], "shopee_user_01")

            self.assertIn("FB: Minh Anh (1000123456789)", res["detected_summary"])
            self.assertIn("TT: @shop_affiliate99", res["detected_summary"])
            self.assertIn("GG: creator.vn@gmail.com", res["detected_summary"])
            self.assertIn("creator.vn@gmail.com", res["detected_searchable"])
            self.assertIn("@shop_affiliate99", res["detected_searchable"])
            self.assertIn("1000123456789", res["detected_searchable"])

            renamed = ad.format_profile_name_with_accounts({"name": "Profile 01", **res})
            self.assertEqual(renamed, "Profile 01 — Minh Anh")
            # Idempotent re-formatting
            renamed2 = ad.format_profile_name_with_accounts({"name": renamed, **res})
            self.assertEqual(renamed2, "Profile 01 — Minh Anh")

    def test_scan_all_profiles_accounts_and_clone_excludes_detected(self) -> None:
        import manager_core as core

        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            cfg_path = tmp_root / "profiles.json"
            prof_root = tmp_root / "profiles"
            prof_root.mkdir(parents=True)

            store = core.ProfileStore(cfg_path)
            p1 = store.upsert({"name": "Profile 01"})
            _create_mock_profile(prof_root / p1["id"])

            stats = core.scan_all_profiles_accounts(store, profile_root=prof_root)
            self.assertEqual(stats["scanned"], 1)
            self.assertEqual(stats["with_accounts"], 1)
            self.assertEqual(stats["errors"], [])

            reloaded = core.ProfileStore(cfg_path)
            saved = reloaded.get(p1["id"])
            self.assertIsNotNone(saved)
            self.assertIn("FB: Minh Anh (1000123456789)", saved["detected_summary"])
            self.assertIn("@shop_affiliate99", saved["detected_searchable"])

            cloned = reloaded.clone_config(p1["id"])
            self.assertEqual(cloned["detected_accounts"], {})
            self.assertEqual(cloned["detected_summary"], "")
            self.assertEqual(cloned["detected_searchable"], "")
            self.assertEqual(cloned["detected_at"], "")

    def test_profile_inspector_renders_detected_accounts(self) -> None:
        import tkinter as tk
        import ui_components

        root = tk.Tk()
        root.withdraw()
        try:
            inspector = ui_components.ProfileInspector(root)
            inspector.set_profile(
                {
                    "id": "p-1",
                    "name": "Profile 01",
                    "detected_accounts": {
                        "facebook": {"logged_in": True, "identifier": "Minh Anh", "uid": "1000123456789"},
                        "tiktok": {"logged_in": True, "identifier": "@shop_affiliate99"},
                    },
                    "detected_summary": "FB: Minh Anh (1000123456789) | TT: @shop_affiliate99",
                    "detected_at": "2026-12-14T23:05:00",
                }
            )
            val = inspector.get_field_value("detected_accounts")
            self.assertIn("Facebook: Minh Anh (UID: 1000123456789)", val)
            self.assertIn("TikTok: @shop_affiliate99", val)
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
