"""Unit tests for reusable Tkinter/ttk components in ui_components.py."""

from __future__ import annotations

import os
import pathlib
import re
import tkinter as tk
from tkinter import ttk
import unittest

import ui_components as uc


class BaseTkTestCase(unittest.TestCase):
    """Manage a hidden Tk root per test case."""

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


class TestNoHardcodedHexColors(unittest.TestCase):
    """Ensure ui_components.py relies on ttk styles/palettes without raw hex colors."""

    def test_no_hex_color_literals_in_source(self) -> None:
        src = pathlib.Path(uc.__file__).read_text(encoding="utf-8")
        matches = re.findall(r"#[0-9a-fA-F]{3,8}\b", src)
        self.assertEqual(matches, [], f"Found hardcoded hex colors: {matches}")


class TestSidebarNav(BaseTkTestCase):
    """Verify SidebarNav sections, selection, badges, styles, and collapse behavior."""

    def _sample_items(self) -> list[dict]:
        return [
            {"key": "profiles", "label": "Hồ sơ", "icon": "🌐", "section": "Quản lý", "badge": "12"},
            {"key": "proxies", "label": "Proxy", "icon": "🛡️", "section": "Quản lý", "badge": None},
            {"key": "extensions", "label": "Extensions", "icon": "🧩", "section": "Tự động hóa", "badge": "3"},
            {"key": "settings", "label": "Cài đặt", "icon": "⚙️", "section": None, "badge": None},
        ]

    def test_sections_active_style_and_selection_callback(self) -> None:
        selected: list[str] = []
        nav = uc.SidebarNav(
            self.root,
            items=self._sample_items(),
            on_select=selected.append,
            active_key="profiles",
        )
        nav.pack(fill="y", side="left")
        self.root.update_idletasks()

        self.assertEqual(nav.cget("style"), "Sidebar.TFrame")
        self.assertFalse(nav.is_collapsed())
        self.assertEqual(int(nav.cget("width")), 220)
        self.assertEqual(nav.get_active(), "profiles")

        self.assertEqual(nav._buttons["profiles"].cget("style"), "SidebarActive.TButton")
        self.assertEqual(nav._buttons["proxies"].cget("style"), "Sidebar.TButton")
        self.assertIn("12", nav._buttons["profiles"].cget("text"))

        section_entries = [payload for kind, payload in nav._layout_entries if kind == "section"]
        self.assertEqual(len(section_entries), 2)
        self.assertEqual(section_entries[0].cget("text"), "Quản lý")
        self.assertEqual(section_entries[1].cget("text"), "Tự động hóa")

        nav._buttons["proxies"].invoke()
        self.assertEqual(selected, ["proxies"])
        self.assertEqual(nav.get_active(), "proxies")
        self.assertEqual(nav._buttons["proxies"].cget("style"), "SidebarActive.TButton")
        self.assertEqual(nav._buttons["profiles"].cget("style"), "Sidebar.TButton")

        nav.set_active("extensions")
        self.assertEqual(nav._buttons["extensions"].cget("style"), "SidebarActive.TButton")
        self.assertEqual(nav._buttons["proxies"].cget("style"), "Sidebar.TButton")

    def test_update_badge_and_collapse_toggle(self) -> None:
        toggled: list[bool] = []
        nav = uc.SidebarNav(
            self.root,
            items=self._sample_items(),
            on_toggle_collapse=toggled.append,
        )
        nav.pack(fill="y", side="left")

        nav.update_badge("proxies", "5")
        self.assertEqual(nav.get_badge("proxies"), "5")
        self.assertIn("5", nav._buttons["proxies"].cget("text"))

        nav.update_badge("proxies", "")
        self.assertIsNone(nav.get_badge("proxies"))
        self.assertNotIn("(", nav._buttons["proxies"].cget("text"))

        nav.update_badge("nonexistent", "9")

        nav.set_collapsed(True)
        self.root.update_idletasks()
        self.assertTrue(nav.is_collapsed())
        self.assertEqual(int(nav.cget("width")), 56)
        self.assertEqual(nav._buttons["profiles"].cget("text"), "🌐")
        section_entries = [payload for kind, payload in nav._layout_entries if kind == "section"]
        for sec_lbl in section_entries:
            self.assertEqual(sec_lbl.winfo_manager(), "")

        nav.toggle_button.invoke()
        self.root.update_idletasks()
        self.assertFalse(nav.is_collapsed())
        self.assertEqual(int(nav.cget("width")), 220)
        self.assertEqual(toggled, [True, False])

        nav.apply_palette({"sidebar": "ignored"})


    def test_collapsible_section_hides_and_shows_its_items(self) -> None:
        nav = uc.SidebarNav(self.root, items=self._sample_items(), folded_sections=("Tự động hóa",))
        nav.pack(fill="y", side="left")
        self.root.update_idletasks()
        self.assertEqual(nav._buttons["extensions"].winfo_manager(), "")
        self.assertEqual(nav._buttons["profiles"].winfo_manager(), "pack")
        header = [p for kind, p in nav._layout_entries if kind == "section"][1]
        self.assertIn("(1)", header.cget("text"))
        header.invoke()
        self.assertEqual(nav._buttons["extensions"].winfo_manager(), "pack")
        header.invoke()
        self.assertEqual(nav._buttons["extensions"].winfo_manager(), "")
        # The narrow rail has no headers to unfold, so every item must stay reachable.
        nav.set_collapsed(True)
        self.assertEqual(nav._buttons["extensions"].winfo_manager(), "pack")


class TestIcons(BaseTkTestCase):
    def test_known_icons_are_drawn_cached_and_unknown_names_are_not(self) -> None:
        import ui_icons

        if os.name != "nt":
            self.skipTest("icon font ships with Windows")
        for name in ui_icons.GLYPHS:
            image = ui_icons.icon(self.root, name, 16, "red")
            self.assertIsNotNone(image, name)
            self.assertGreater(len(image.tk.call(image, "data")), 0)
        self.assertIs(ui_icons.icon(self.root, "add", 16, "red"), ui_icons.icon(self.root, "add", 16, "red"))
        self.assertIsNone(ui_icons.icon(self.root, "🌐", 16, "red"))


class TestKpiStrip(BaseTkTestCase):
    """Verify KpiStrip grid layout, styles, count updates, and click callbacks."""

    def test_cards_styles_counts_and_click_callbacks(self) -> None:
        clicked: list[str] = []
        strip = uc.KpiStrip(self.root, on_select_filter=clicked.append)
        strip.pack(fill="x")
        self.root.update_idletasks()

        expected_keys = ("total", "running", "proxy_error", "attention")
        self.assertEqual(tuple(strip.cards.keys()), expected_keys)

        self.assertEqual(strip.cards["total"].cget("style"), "ChipActive.TButton")
        self.assertEqual(strip.cards["running"].cget("style"), "Chip.TButton")
        strip.set_active("running")
        self.assertEqual(strip.cards["total"].cget("style"), "Chip.TButton")
        self.assertEqual(strip.cards["running"].cget("style"), "ChipActive.TButton")

        strip.update_counts({"total": 42, "running": 7, "proxy_error": 2, "attention": 5})
        self.assertEqual(
            strip.get_counts(),
            {"total": 42, "running": 7, "proxy_error": 2, "attention": 5},
        )
        self.assertEqual(strip.count_vars["running"].get(), "7")
        self.assertIn("Đang mở", strip.cards["running"].cget("text"))
        self.assertIn("7", strip.cards["running"].cget("text"))

        strip.update_counts({"total": 10})
        self.assertEqual(
            strip.get_counts(),
            {"total": 10, "running": 0, "proxy_error": 0, "attention": 0},
        )

        for key in ("running", "proxy_error", "attention"):
            strip.cards[key].invoke()
        strip.trigger_filter("total")
        self.root.update()
        self.assertEqual(clicked, ["running", "proxy_error", "attention", "total"])

        strip.apply_palette({"surface": "ignored"})


class TestProfileInspector(BaseTkTestCase):
    """Verify ProfileInspector empty state, populated profile specs, and quick actions."""

    def test_empty_and_populated_profile_and_buttons(self) -> None:
        events: list[str] = []
        inspector = uc.ProfileInspector(
            self.root,
            on_open=lambda: events.append("open"),
            on_edit=lambda: events.append("edit"),
            on_close=lambda: events.append("close"),
            on_copy_2fa=lambda: events.append("copy_2fa"),
        )
        inspector.pack(fill="y", side="right")
        self.root.update_idletasks()

        self.assertEqual(int(inspector.cget("width")), 300)
        self.assertEqual(str(inspector.open_button.cget("state")), "disabled")
        self.assertEqual(str(inspector.edit_button.cget("state")), "disabled")
        self.assertEqual(str(inspector.copy_2fa_button.cget("state")), "disabled")
        self.assertEqual(str(inspector.close_button.cget("state")), "normal")
        self.assertIn("Chưa chọn hồ sơ", inspector.empty_label.cget("text") or inspector._empty_var.get())
        self.assertIsNone(inspector.get_profile())

        sample_profile = {
            "id": "prof-001",
            "name": "Shop US #1",
            "platform": "Shopee",
            "group": "Thương mại điện tử",
            "tags": ["vip", "us"],
            "fingerprint_seed": 48123,
            "fp_gpu_vendor": "NVIDIA",
            "fp_gpu_renderer": "RTX 4060",
            "fp_hardware_concurrency": "8",
            "fp_device_memory": "16",
            "fp_screen_width": "1920",
            "fp_screen_height": "1080",
            "extensions": [r"D:\ext\ublock", r"D:\ext\metamask"],
            "notes": "Tài khoản chính chạy quảng cáo.",
        }
        inspector.set_profile(
            sample_profile,
            status="Đang mở",
            proxy_label="US-Static-01 (198.51.100.10:8080)",
            geo_label="en-US • America/New_York",
        )

        self.assertEqual(str(inspector.open_button.cget("state")), "normal")
        self.assertEqual(str(inspector.edit_button.cget("state")), "normal")
        self.assertEqual(str(inspector.copy_2fa_button.cget("state")), "disabled")
        self.assertEqual(inspector.get_field_value("name"), "Shop US #1")
        self.assertEqual(inspector.get_field_value("id"), "prof-001")
        self.assertEqual(inspector.get_field_value("status"), "Đang mở")
        self.assertEqual(inspector.get_field_value("platform"), "Shopee")
        self.assertEqual(inspector.get_field_value("group_tags"), "Thương mại điện tử • vip, us")
        self.assertEqual(inspector.get_field_value("fingerprint_seed"), "48123")
        self.assertEqual(inspector.get_field_value("gpu"), "NVIDIA / RTX 4060")
        self.assertEqual(inspector.get_field_value("hardware"), "8 cores / 16 GB RAM")
        self.assertEqual(inspector.get_field_value("screen"), "1920x1080")
        self.assertEqual(inspector.get_field_value("proxy"), "US-Static-01 (198.51.100.10:8080)")
        self.assertEqual(inspector.get_field_value("geo"), "en-US • America/New_York")
        self.assertEqual(inspector.get_field_value("extensions"), "2 (ublock, metamask)")
        self.assertEqual(inspector.get_field_value("notes"), "Tài khoản chính chạy quảng cáo.")

        self.assertEqual(inspector.open_button.cget("text"), "Đóng và lưu")
        self.assertEqual(inspector.edit_button.cget("text"), "Sửa")
        self.assertEqual(inspector.close_button.cget("text"), "Đóng panel")

        inspector.open_button.invoke()
        inspector.edit_button.invoke()
        inspector.close_button.invoke()
        self.assertEqual(events, ["open", "edit", "close"])

        # Empty rows are left out; hardware details start folded.
        self.assertEqual(inspector._rows["notes"].winfo_manager(), "pack")
        self.assertEqual(inspector._rows["channel_url"].winfo_manager(), "")
        self.assertEqual(inspector._tech_frame.winfo_manager(), "")
        inspector.tech_button.invoke()
        self.assertEqual(inspector._tech_frame.winfo_manager(), "pack")

        inspector.set_profile(sample_profile, status="Sẵn sàng")
        self.assertEqual(inspector.open_button.cget("text"), "Mở trình duyệt")

        social_profile = {
            **sample_profile,
            "account_status": "Live",
            "account_username": "shop_us",
            "account_email": "shop@example.com",
            "account_2fa_secret": "JBSWY3DPEHPK3PXP",
            "channel_url": "https://shopee.vn/shop_us",
            "last_warmed_at": "2026-11-30T10:00:00",
        }
        inspector.set_profile(social_profile)
        self.assertEqual(str(inspector.copy_2fa_button.cget("state")), "normal")
        self.assertEqual(inspector.get_field_value("account_status"), "Live")
        self.assertEqual(inspector.get_field_value("account_user"), "shop_us / shop@example.com")
        self.assertEqual(inspector.get_field_value("channel_url"), "https://shopee.vn/shop_us")
        self.assertEqual(inspector.get_field_value("last_warmed_at"), "2026-11-30T10:00:00")
        inspector.copy_2fa_button.invoke()
        self.assertEqual(events, ["open", "edit", "close", "copy_2fa"])

        inspector.set_profile(None)
        self.assertEqual(inspector.get_field_value("name"), "—")
        self.assertEqual(str(inspector.open_button.cget("state")), "disabled")
        self.assertEqual(str(inspector.copy_2fa_button.cget("state")), "disabled")

    def test_self_collapse_when_no_on_close_callback(self) -> None:
        inspector = uc.ProfileInspector(self.root)
        inspector.pack(fill="y", side="right")
        self.assertFalse(inspector.is_collapsed())

        inspector.close_button.invoke()
        self.assertTrue(inspector.is_collapsed())
        self.assertEqual(int(inspector.cget("width")), 0)

        inspector.set_collapsed(False)
        self.assertFalse(inspector.is_collapsed())
        self.assertEqual(int(inspector.cget("width")), 300)
        inspector.apply_palette({"surface": "ignored"})


if __name__ == "__main__":
    unittest.main()
