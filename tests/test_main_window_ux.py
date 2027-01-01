"""Layout and interaction checks for the main window."""

from __future__ import annotations

import pathlib
import re
import tkinter as tk
import unittest

import app as app_module
import manager_core as core


def _profile(pid: str, name: str, **extra) -> dict:
    return {**core.default_profile(), "id": pid, "name": name, **extra}


class LabelTests(unittest.TestCase):
    def test_controls_use_words_or_line_icons_instead_of_emoji(self) -> None:
        emoji = re.compile("[\U0001F300-\U0001FAFF\u23E9-\u23FA\u2600-\u26FF\u2705\u270E\u2728\u2B05-\u2B07\uFE0F]")
        root = pathlib.Path(app_module.__file__).parent
        found = []
        for path in (root / "app.py", *sorted((root / "src" / "ui").glob("*.py"))):
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if re.search(r"\btext=|Label\(|Button\(|_var\.set\(", line) and emoji.search(line):
                    found.append(f"{path.name}:{number}: {line.strip()[:80]}")
        self.assertEqual(found, [])


class MainWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        try:
            cls.win = app_module.DuzkManager(app_module.personal_user(), personal_mode=True, enable_recovery=False)
        except tk.TclError as exc:
            raise unittest.SkipTest(f"Tk display unavailable: {exc}")
        cls.saved = cls.win.store.profiles

    @classmethod
    def tearDownClass(cls) -> None:
        cls.win.store.profiles = cls.saved
        cls.win._destroyed = True
        cls.win.destroy()

    def setUp(self) -> None:
        self.win.store.profiles = [
            _profile("p1", "Shop A", platform="Facebook", group="Shop"),
            _profile("p2", "Kênh B", platform="TikTok", group="Nội dung"),
        ]
        self.win.runtime_state.clear()
        self.win._clear_filters()
        self.win._set_inspector_visible(True)
        self.win.tree.selection_remove(*self.win.tree.selection())

    def _resize(self, size: str) -> None:
        self.win.geometry(size)
        for _ in range(3):
            self.win.update()

    def test_list_details_and_footer_all_fit_at_default_and_minimum_size(self) -> None:
        for size in ("1340x780", "1040x650"):
            with self.subTest(size=size):
                self._resize(size)
                right = self.win.winfo_rootx() + self.win.winfo_width()
                bottom = self.win.winfo_rooty() + self.win.winfo_height()
                for widget in (self.win.tree, self.win.inspector, self.win.footer, self.win.add_button, self.win.more_button):
                    self.assertTrue(widget.winfo_ismapped())
                    self.assertGreater(widget.winfo_width(), 20)
                    self.assertLessEqual(widget.winfo_rootx() + widget.winfo_width(), right)
                    self.assertLessEqual(widget.winfo_rooty() + widget.winfo_height(), bottom)
                shown = self.win.tree.cget("displaycolumns")
                self.assertIn("status", [str(c) for c in shown])
                total = self.win.tree.column("#0", "width") + sum(self.win.tree.column(c, "width") for c in shown)
                self.assertLessEqual(total, self.win.tree.winfo_width() + 2)

    def test_status_is_a_coloured_dot_plus_text_and_rows_stay_readable(self) -> None:
        self.win.runtime_state["p1"] = "Đang mở"
        self.win._refresh()
        running, ready = self.win.tree.item("p1"), self.win.tree.item("p2")
        self.assertTrue(running["image"])
        self.assertNotEqual(running["image"], ready["image"])
        self.assertIn("Đang mở", running["values"])
        self.assertNotIn("running", running["tags"])

    def test_pinned_profiles_keep_their_star(self) -> None:
        self.win.store.profiles[0]["pinned"] = True
        self.win._refresh()
        self.assertIn("★ Shop A", self.win.tree.item("p1", "values"))

    def test_chips_and_filter_button_show_what_is_filtered(self) -> None:
        self.win._on_kpi_filter("running")
        self.assertEqual(self.win.kpi_strip.cards["running"].cget("style"), "ChipActive.TButton")
        self.win._clear_filters()
        self.assertEqual(self.win.kpi_strip.cards["total"].cget("style"), "ChipActive.TButton")
        self.win.platform_filter_var.set("TikTok")
        self.win._refresh()
        self.assertEqual(self.win.tree.get_children(), ("p2",))
        self.assertIn("(1)", self.win.filter_button.cget("text"))
        self.win._clear_filters()
        self.assertEqual(len(self.win.tree.get_children()), 2)

    def test_empty_states_offer_the_next_step(self) -> None:
        self.assertEqual(self.win.empty_state.winfo_manager(), "")
        self.win.search_var.set("không-có-hồ-sơ-này")
        self.assertEqual(self.win.empty_state.winfo_manager(), "place")
        self.win.empty_button.invoke()
        self.assertEqual(self.win.search_var.get(), "")
        self.assertEqual(self.win.empty_state.winfo_manager(), "")
        self.win.store.profiles = []
        self.win._refresh()
        self.assertEqual(self.win.empty_button.cget("text"), "Thêm hồ sơ đầu tiên")

    def test_actions_stay_reachable_when_details_are_hidden(self) -> None:
        self.win._set_inspector_visible(False)
        self.assertEqual(self.win.selection_bar.winfo_manager(), "pack")
        self.win._set_inspector_visible(True)
        self.assertEqual(self.win.selection_bar.winfo_manager(), "")
        for key in ("open", "close", "workflow", "edit", "copy_2fa", "delete"):
            self.assertIn(key, self.win._more_menu_indices)

    def test_keyboard_shortcuts_are_bound(self) -> None:
        for sequence in ("<Control-f>", "<Control-n>"):
            self.assertTrue(self.win.bind(sequence))
        for sequence in ("<Return>", "<F2>"):
            self.assertTrue(self.win.tree.bind(sequence))

    def test_theme_switch_keeps_dots_and_icons(self) -> None:
        before = self.win.tree.item("p1", "image")
        self.win._toggle_theme()
        try:
            self.assertTrue(self.win.tree.item("p1", "image"))
            self.assertNotEqual(before, self.win.tree.item("p1", "image"))
        finally:
            self.win._toggle_theme()


if __name__ == "__main__":
    unittest.main()
