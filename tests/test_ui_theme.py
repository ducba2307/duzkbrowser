"""Unit tests for ui_theme.py."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import ttk
import types
import unittest
from unittest import mock

import ui_theme


EXPECTED_PALETTE_KEYS = {
    "bg",
    "surface",
    "sidebar",
    "muted",
    "border",
    "fg",
    "muted_fg",
    "accent",
    "accent_hover",
    "primary",
    "primary_hover",
    "danger",
    "danger_hover",
    "success",
    "warning",
    "selection",
    "stripe",
    "danger_fg",
    "info",
    "disabled_fg",
}

REQUIRED_TTK_STYLES = [
    "TFrame",
    "Card.TFrame",
    "Sidebar.TFrame",
    "Header.TFrame",
    "Kpi.TFrame",
    "TLabel",
    "Title.TLabel",
    "Subtitle.TLabel",
    "Section.TLabel",
    "Card.TLabel",
    "Sidebar.TLabel",
    "Muted.TLabel",
    "Pill.TLabel",
    "KpiValue.TLabel",
    "KpiLabel.TLabel",
    "TButton",
    "Accent.TButton",
    "Primary.TButton",
    "Danger.TButton",
    "Sidebar.TButton",
    "SidebarActive.TButton",
    "Ghost.TButton",
    "TEntry",
    "TCombobox",
    "Treeview",
    "Treeview.Heading",
    "TNotebook",
    "TNotebook.Tab",
    "TScrollbar",
    "TCheckbutton",
    "TRadiobutton",
    "TLabelframe",
    "TLabelframe.Label",
    "TSeparator",
]


class PaletteAndModeTests(unittest.TestCase):
    def test_palettes_have_exact_tokens(self) -> None:
        self.assertEqual(set(ui_theme.DARK_PALETTE.keys()), EXPECTED_PALETTE_KEYS)
        self.assertEqual(set(ui_theme.LIGHT_PALETTE.keys()), EXPECTED_PALETTE_KEYS)
        self.assertEqual(ui_theme.DARK_PALETTE["bg"], "#101218")
        self.assertEqual(ui_theme.DARK_PALETTE["surface"], "#171A22")
        self.assertEqual(ui_theme.LIGHT_PALETTE["bg"], "#F6F7FA")
        self.assertEqual(ui_theme.LIGHT_PALETTE["surface"], "#FFFFFF")

    def test_text_is_readable_on_every_background(self) -> None:
        def lum(color: str) -> float:
            parts = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
            r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
            return 0.2126 * r + 0.7152 * g + 0.0722 * b

        def ratio(a: str, b: str) -> float:
            hi, lo = sorted((lum(a), lum(b)), reverse=True)
            return (hi + 0.05) / (lo + 0.05)

        for mode, p in ui_theme.PALETTES.items():
            for fg in ("fg", "muted_fg", "success", "warning", "danger_fg", "info"):
                for bg in ("bg", "surface", "stripe", "muted", "selection"):
                    self.assertGreaterEqual(ratio(p[fg], p[bg]), 4.5, f"{mode}: {fg} on {bg}")
            for bg in ("accent", "accent_hover", "primary", "primary_hover", "danger", "danger_hover"):
                self.assertGreaterEqual(ratio("#FFFFFF", p[bg]), 4.5, f"{mode}: white on {bg}")

    def test_default_mode_and_palette_copy(self) -> None:
        tm = ui_theme.ThemeManager()
        self.assertEqual(tm.mode, "dark")
        p = tm.palette
        self.assertEqual(p, ui_theme.DARK_PALETTE)
        p["bg"] = "#000000"
        self.assertEqual(tm.palette["bg"], "#101218")

    def test_set_mode_and_invalid_mode(self) -> None:
        tm = ui_theme.ThemeManager(mode="light")
        self.assertEqual(tm.mode, "light")
        self.assertEqual(tm.palette, ui_theme.LIGHT_PALETTE)

        tm.set_mode("DARK")
        self.assertEqual(tm.mode, "dark")

        with self.assertRaises(ValueError):
            tm.set_mode("sepia")
        with self.assertRaises(ValueError):
            ui_theme.ThemeManager(mode="invalid")

    def test_toggle_without_root(self) -> None:
        tm = ui_theme.ThemeManager(mode="dark")
        self.assertEqual(tm.toggle(None), "light")
        self.assertEqual(tm.mode, "light")
        self.assertEqual(tm.toggle(None), "dark")
        self.assertEqual(tm.mode, "dark")


class DpiAwarenessTests(unittest.TestCase):
    def test_shcore_primary_path_on_windows(self) -> None:
        shcore = mock.Mock()
        user32 = mock.Mock()
        fake_windll = types.SimpleNamespace(shcore=shcore, user32=user32)

        with mock.patch.object(ui_theme.os, "name", "nt"), mock.patch.object(
            ui_theme.ctypes, "windll", fake_windll, create=True
        ):
            result = ui_theme.enable_dpi_awareness()

        self.assertTrue(result)
        shcore.SetProcessDpiAwareness.assert_called_once_with(1)
        user32.SetProcessDPIAware.assert_not_called()

    def test_fallback_to_user32_when_shcore_fails(self) -> None:
        shcore = mock.Mock()
        shcore.SetProcessDpiAwareness.side_effect = OSError("not supported")
        user32 = mock.Mock()
        fake_windll = types.SimpleNamespace(shcore=shcore, user32=user32)

        with mock.patch.object(ui_theme.os, "name", "nt"), mock.patch.object(
            ui_theme.ctypes, "windll", fake_windll, create=True
        ):
            result = ui_theme.enable_dpi_awareness()

        self.assertTrue(result)
        shcore.SetProcessDpiAwareness.assert_called_once_with(1)
        user32.SetProcessDPIAware.assert_called_once_with()

    def test_never_raises_when_both_dpi_apis_fail(self) -> None:
        shcore = mock.Mock()
        shcore.SetProcessDpiAwareness.side_effect = RuntimeError("boom")
        user32 = mock.Mock()
        user32.SetProcessDPIAware.side_effect = AttributeError("missing")
        fake_windll = types.SimpleNamespace(shcore=shcore, user32=user32)

        with mock.patch.object(ui_theme.os, "name", "nt"), mock.patch.object(
            ui_theme.ctypes, "windll", fake_windll, create=True
        ):
            result = ui_theme.enable_dpi_awareness()

        self.assertFalse(result)

    def test_noop_on_non_windows(self) -> None:
        with mock.patch.object(ui_theme.os, "name", "posix"):
            self.assertFalse(ui_theme.enable_dpi_awareness())


class PreferencePersistenceTests(unittest.TestCase):
    def test_save_and_load_atomic_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            prefs_file = Path(tmpdir) / "nested" / "theme_prefs.json"
            tm = ui_theme.ThemeManager(mode="light", prefs_path=prefs_file)
            saved_path = tm.save_preference()

            self.assertEqual(saved_path, prefs_file)
            self.assertTrue(prefs_file.exists())
            data = json.loads(prefs_file.read_text(encoding="utf-8"))
            self.assertEqual(data, {"mode": "light"})

            tm2 = ui_theme.ThemeManager(mode="dark", prefs_path=prefs_file)
            loaded = tm2.load_preference()
            self.assertEqual(loaded, "light")
            self.assertEqual(tm2.mode, "light")

            # Verify no leftover temp files remain.
            leftovers = [p.name for p in prefs_file.parent.iterdir() if p.name.startswith(".tmp_theme_")]
            self.assertEqual(leftovers, [])

    def test_load_missing_or_corrupt_preference_falls_back_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            missing_file = Path(tmpdir) / "does_not_exist.json"
            tm = ui_theme.ThemeManager(mode="dark", prefs_path=missing_file)
            self.assertEqual(tm.load_preference(), "dark")

            corrupt_file = Path(tmpdir) / "corrupt.json"
            corrupt_file.write_text("{not valid json", encoding="utf-8")
            tm_corrupt = ui_theme.ThemeManager(mode="light", prefs_path=corrupt_file)
            self.assertEqual(tm_corrupt.load_preference(), "light")

            bad_mode_file = Path(tmpdir) / "bad_mode.json"
            bad_mode_file.write_text(json.dumps({"mode": "neon"}), encoding="utf-8")
            tm_bad = ui_theme.ThemeManager(mode="dark", prefs_path=bad_mode_file)
            self.assertEqual(tm_bad.load_preference(), "dark")

    def test_none_prefs_path_uses_safe_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            default_path = Path(tmpdir) / "ui-theme.json"
            with mock.patch.object(ui_theme, "DEFAULT_PREFS_PATH", default_path):
                tm = ui_theme.ThemeManager(mode="light", prefs_path=None)
                self.assertEqual(tm.prefs_path, default_path)
                tm.save_preference()
                self.assertTrue(default_path.exists())

                tm2 = ui_theme.ThemeManager(mode="dark", prefs_path=None)
                self.assertEqual(tm2.load_preference(), "light")


class TkinterThemeTests(unittest.TestCase):
    def setUp(self) -> None:
        try:
            self.root = tk.Tk()
            self.root.withdraw()
        except tk.TclError as exc:
            self.skipTest(f"Tkinter display unavailable: {exc}")

    def tearDown(self) -> None:
        if getattr(self, "root", None) is not None:
            try:
                self.root.destroy()
            except tk.TclError:
                pass

    def test_apply_configures_clam_root_and_all_ttk_styles(self) -> None:
        tm = ui_theme.ThemeManager(mode="dark")
        style = tm.apply(self.root)

        self.assertEqual(style.theme_use(), "clam")
        self.assertEqual(self.root.cget("background").lower(), ui_theme.DARK_PALETTE["bg"].lower())

        for style_name in REQUIRED_TTK_STYLES:
            bg = style.lookup(style_name, "background")
            self.assertTrue(bg or style_name in ("TEntry", "TCombobox"), f"Missing style config for {style_name}")

        self.assertEqual(style.lookup("Card.TFrame", "relief"), "raised")
        self.assertEqual(str(style.lookup("Card.TFrame", "borderwidth")), "1")
        self.assertEqual(style.lookup("Card.TFrame", "background").lower(), ui_theme.DARK_PALETTE["surface"].lower())
        self.assertEqual(style.lookup("Sidebar.TFrame", "background").lower(), ui_theme.DARK_PALETTE["sidebar"].lower())
        self.assertEqual(style.lookup("Accent.TButton", "background").lower(), ui_theme.DARK_PALETTE["accent"].lower())
        self.assertEqual(style.lookup("Primary.TButton", "background").lower(), ui_theme.DARK_PALETTE["selection"].lower())
        self.assertEqual(style.lookup("Danger.TButton", "background").lower(), ui_theme.DARK_PALETTE["danger"].lower())

        # Toggle to light mode and verify styles update cleanly.
        new_mode = tm.toggle(self.root)
        self.assertEqual(new_mode, "light")
        self.assertEqual(self.root.cget("background").lower(), ui_theme.LIGHT_PALETTE["bg"].lower())
        self.assertEqual(style.lookup("Card.TFrame", "background").lower(), ui_theme.LIGHT_PALETTE["surface"].lower())
        self.assertEqual(style.lookup("Sidebar.TFrame", "background").lower(), ui_theme.LIGHT_PALETTE["sidebar"].lower())

    def test_number_fields_and_group_boxes_follow_the_theme(self) -> None:
        for mode, palette in ui_theme.PALETTES.items():
            ui_theme.ThemeManager(mode=mode).apply(self.root)
            style = ttk.Style(self.root)
            self.assertEqual(style.lookup("TSpinbox", "fieldbackground"), palette["surface"])
            self.assertEqual(style.lookup("TSpinbox", "foreground"), palette["fg"])
            for name in ("TSpinbox", "TEntry"):
                self.assertEqual(style.lookup(name, "background", ("readonly",)), palette["surface"])
            for name in ("TLabelframe", "TLabelframe.Label", "TLabel", "TCheckbutton"):
                self.assertEqual(style.lookup(name, "background"), palette["bg"], f"{mode} {name}")

    def test_checkboxes_are_redrawn_for_each_theme(self) -> None:
        if os.name != "nt":
            self.skipTest("icon font ships with Windows")
        box = ttk.Checkbutton(self.root, text="x")
        box.pack()
        for mode in ("dark", "light", "dark"):
            ui_theme.ThemeManager(mode=mode).apply(self.root)
            self.root.update()
            style = ttk.Style(self.root)
            self.assertIn(f"{mode}Check.indicator", str(style.layout("TCheckbutton")))
            self.assertIn(f"{mode}Radio.indicator", str(style.layout("TRadiobutton")))
            self.assertEqual(style.lookup("TSeparator", "lightcolor"), ui_theme.PALETTES[mode]["border"])

    def test_labels_and_choices_on_a_card_take_the_card_colour(self) -> None:
        card = ttk.Frame(self.root, style="Card.TFrame")
        on_card = [ttk.Label(card, text="a"), ttk.Checkbutton(card, text="b"), ttk.Radiobutton(card, text="c")]
        outside = ttk.Checkbutton(self.root, text="d")
        ui_theme.ThemeManager(mode="dark").theme_widget_tree(self.root)
        self.assertEqual(
            [str(w.cget("style")) for w in on_card], ["Card.TLabel", "Card.TCheckbutton", "Card.TRadiobutton"]
        )
        self.assertEqual(str(outside.cget("style")), "")

    def test_text_boxes_use_a_themed_border(self) -> None:
        for widget in (tk.Text(self.root), tk.Listbox(self.root)):
            for mode, palette in ui_theme.PALETTES.items():
                ui_theme.ThemeManager(mode=mode).theme_widget_tree(widget)
                self.assertEqual(int(str(widget.cget("borderwidth"))), 0)
                self.assertEqual(int(str(widget.cget("highlightthickness"))), 1)
                self.assertEqual(str(widget.cget("highlightbackground")), palette["border"])

    def test_closing_a_dialog_at_once_leaves_no_pending_resize(self) -> None:
        self.root.update()
        before = set(self.root.tk.splitlist(self.root.tk.call("after", "info")))
        top = tk.Toplevel(self.root)
        ui_theme.ThemeManager(mode="dark").theme_widget_tree(top)
        top.destroy()
        after = set(self.root.tk.splitlist(self.root.tk.call("after", "info")))
        self.assertEqual(after - before, set())

    def test_dialog_headings_line_up_with_their_cells(self) -> None:
        tree = ttk.Treeview(self.root, columns=("name", "count"), show="headings")
        tree.column("name", anchor="w")
        tree.column("count", anchor="center")
        ui_theme.ThemeManager(mode="dark").theme_widget_tree(tree)
        self.assertEqual(str(tree.heading("name", "anchor")), "w")
        self.assertEqual(str(tree.heading("count", "anchor")), "center")

    def test_selected_tab_keeps_its_place(self) -> None:
        ui_theme.ThemeManager(mode="dark").apply(self.root)
        style = ttk.Style(self.root)
        self.assertEqual(
            str(style.lookup("TNotebook.Tab", "padding", ("selected",))),
            str(style.lookup("TNotebook.Tab", "padding")),
        )

    def test_dialog_grows_when_its_content_does_not_fit(self) -> None:
        top = tk.Toplevel(self.root)
        top.geometry("200x80")
        box = ttk.Frame(top, width=320, height=240)
        box.pack()
        ui_theme.ThemeManager(mode="dark").theme_widget_tree(top)
        self.root.update()
        self.assertGreaterEqual(top.winfo_width(), 320)
        self.assertGreaterEqual(top.winfo_height(), 240)

    def test_configure_treeview_tags(self) -> None:
        tree = ttk.Treeview(self.root, columns=("name",), show="headings")
        tm = ui_theme.ThemeManager(mode="dark")
        tm.configure_treeview(tree)

        self.assertEqual(str(tree.tag_configure("running", "foreground")).lower(), ui_theme.DARK_PALETTE["success"].lower())
        self.assertEqual(str(tree.tag_configure("proxy_error", "foreground")).lower(), ui_theme.DARK_PALETTE["danger_fg"].lower())
        self.assertEqual(str(tree.tag_configure("attention", "foreground")).lower(), ui_theme.DARK_PALETTE["warning"].lower())
        self.assertEqual(str(tree.tag_configure("ready", "foreground")).lower(), ui_theme.DARK_PALETTE["fg"].lower())
        self.assertEqual(str(tree.tag_configure("even", "background")).lower(), ui_theme.DARK_PALETTE["surface"].lower())
        self.assertEqual(str(tree.tag_configure("odd", "background")).lower(), ui_theme.DARK_PALETTE["stripe"].lower())

        tm.set_mode("light")
        tm.configure_treeview(tree)
        self.assertEqual(str(tree.tag_configure("running", "foreground")).lower(), ui_theme.LIGHT_PALETTE["success"].lower())
        self.assertEqual(str(tree.tag_configure("odd", "background")).lower(), ui_theme.LIGHT_PALETTE["stripe"].lower())

    def test_theme_widget_tree_recursive_raw_tk_widgets(self) -> None:
        top = tk.Toplevel(self.root)
        top.withdraw()
        menubar = tk.Menu(top, tearoff=0)
        submenu = tk.Menu(menubar, tearoff=0)
        submenu.add_command(label="Item")
        menubar.add_cascade(label="File", menu=submenu)
        top.configure(menu=menubar)

        frame = tk.Frame(top)
        label = tk.Label(frame, text="Status")
        text = tk.Text(frame, height=2, width=20)
        listbox = tk.Listbox(frame, height=3)
        canvas = tk.Canvas(frame, width=40, height=20)
        tree = ttk.Treeview(frame, columns=("col",), show="headings")
        for w in (frame, label, text, listbox, canvas, tree):
            w.pack()

        tm = ui_theme.ThemeManager(mode="dark")
        tm.theme_widget_tree(top)

        dark = ui_theme.DARK_PALETTE
        self.assertEqual(top.cget("background").lower(), dark["bg"].lower())
        self.assertEqual(frame.cget("background").lower(), dark["bg"].lower())
        self.assertEqual(label.cget("background").lower(), dark["bg"].lower())
        self.assertEqual(label.cget("foreground").lower(), dark["fg"].lower())
        self.assertEqual(text.cget("background").lower(), dark["surface"].lower())
        self.assertEqual(text.cget("foreground").lower(), dark["fg"].lower())
        self.assertEqual(listbox.cget("background").lower(), dark["surface"].lower())
        self.assertEqual(canvas.cget("background").lower(), dark["bg"].lower())
        self.assertEqual(str(menubar.cget("background")).lower(), dark["surface"].lower())
        self.assertEqual(str(submenu.cget("background")).lower(), dark["surface"].lower())
        self.assertEqual(str(tree.tag_configure("running", "foreground")).lower(), dark["success"].lower())

        tm.set_mode("light")
        tm.theme_widget_tree(top)
        light = ui_theme.LIGHT_PALETTE
        self.assertEqual(str(top.cget("background")).lower(), light["bg"].lower())
        self.assertEqual(str(text.cget("background")).lower(), light["surface"].lower())
        self.assertEqual(str(text.cget("foreground")).lower(), light["fg"].lower())
        self.assertEqual(str(submenu.cget("foreground")).lower(), light["fg"].lower())
        self.assertEqual(str(tree.tag_configure("even", "background")).lower(), light["surface"].lower())


if __name__ == "__main__":
    unittest.main()
