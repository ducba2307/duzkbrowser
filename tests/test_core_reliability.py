"""Regression tests: portable secrets, store ownership, session lifecycle and unified launch."""

from __future__ import annotations

import asyncio
import queue
import tempfile
import threading
import tkinter as tk
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import app
import duzk_engine
import duzk_mcp_server as mcp
import manager_core as core
import sync_core
import warmup_presets
from duzk_engine import launcher

PID = "11111111-1111-4111-8111-111111111111"
TOTP = "JBSWY3DPEHPK3PXP"


class Machine:
    """Per-machine cipher standing in for DPAPI: another machine cannot decrypt."""

    def __init__(self, name: str) -> None:
        self.prefix = f"enc:{name}:"

    def protect(self, value: str) -> str:
        return self.prefix + value if value else ""

    def unprotect(self, value: str) -> str:
        if not value:
            return ""
        if not value.startswith(self.prefix):
            raise OSError("Key not valid for use in specified state")
        return value[len(self.prefix):]

    def active(self):
        return patch.multiple(core, protect_secret=self.protect, unprotect_secret=self.unprotect)


class PumpOnlyContext:
    """Like Playwright's sync context: close events arrive only while it is pumped."""

    def __init__(self) -> None:
        self.pages: list[object] = [object()]
        self.closed = False

    def _sync(self, coro):
        asyncio.run(coro)
        self.pages = []

    def new_page(self) -> object:
        return object()

    def close(self) -> None:
        self.closed = True


class StillOpenContext(PumpOnlyContext):
    def _sync(self, coro):
        asyncio.run(coro)


def _worker(root: Path, *, proxied: bool) -> app.BrowserWorker:
    profile = core.default_profile()
    profile.update(
        id=PID,
        fingerprint_seed=12345,
        home_url="",
        start_pages=[],
        account_2fa_secret=core.protect_secret(TOTP),
    )
    proxy = {}
    if proxied:
        proxy = {
            "proxy_server": "http://127.0.0.1:9",
            "health": {"ok": True, "checked_at": datetime.now().isoformat()},
        }
    return app.BrowserWorker(profile, proxy, queue.Queue())


class PortableSecretTests(unittest.TestCase):
    def test_backup_restores_account_secrets_on_another_machine(self) -> None:
        a, b = Machine("A"), Machine("B")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.multiple(core, DATA_ROOT=root, PROFILE_ROOT=root / "a", BACKUP_ROOT=root / "bk"):
                (root / "bk").mkdir()
                profile = {
                    "id": PID,
                    "name": "P",
                    "fingerprint_seed": 12345,
                    "proxy_password": a.protect("px"),
                    "account_password": a.protect("pw"),
                    "account_2fa_secret": a.protect(TOTP),
                }
                with a.active():
                    bundle = core.backup_profile(profile, "secret-pass")
                with b.active(), patch.object(core, "PROFILE_ROOT", root / "b"):
                    store = core.ProfileStore(root / "b.json")
                    restored = core.restore_profile_backup(bundle, "secret-pass", store)
                    self.assertEqual(core.unprotect_secret(restored["proxy_password"]), "px")
                    self.assertEqual(core.unprotect_secret(restored["account_password"]), "pw")
                    self.assertEqual(core.unprotect_secret(restored["account_2fa_secret"]), TOTP)
                self.assertFalse([key for key in restored if key.endswith("_plain")])

    def test_old_backup_with_foreign_ciphertext_is_cleared_and_reported(self) -> None:
        with Machine("B").active():
            profile = {"proxy_password_plain": "px", "account_password": Machine("A").protect("pw")}
            core.restore_portable_secrets(profile)
            self.assertEqual(profile["account_password"], "")
            self.assertIn("account_password", profile["last_error"])
            self.assertEqual(core.unprotect_secret(profile["proxy_password"]), "px")

    def test_undecryptable_secret_is_never_returned_as_the_secret(self) -> None:
        foreign = Machine("A").protect("pw")
        with Machine("B").active():
            self.assertEqual(app._safe_unprotect_secret(foreign), "")
            self.assertEqual(mcp._safe_unprotect(foreign), "")
            self.assertEqual(app._safe_unprotect_secret("legacy-plain"), "legacy-plain")


    def test_saving_a_profile_keeps_a_secret_this_machine_cannot_read(self) -> None:
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk unavailable: {exc}")
        self.addCleanup(root.destroy)
        foreign = Machine("A").protect("pw")
        with tempfile.TemporaryDirectory() as tmp, Machine("B").active():
            profile = {**core.default_profile(), "id": PID, "name": "P", "account_password": foreign}
            dialog = app.ProfileDialog(root, core.ProxyStore(Path(tmp) / "x.json"), profile=profile)
            self.assertEqual(dialog.account_password_var.get(), "")
            dialog._save()
            self.assertEqual(dialog.result["account_password"], foreign)


class SyncTests(unittest.TestCase):
    def test_sync_carries_proxy_password_content_and_links(self) -> None:
        a, b = Machine("A"), Machine("B")
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp) / "a", Path(tmp) / "b"
            src.mkdir()
            dst.mkdir()
            proxies = core.ProxyStore(src / "proxies.json")
            proxies.upsert({"name": "x", "proxy_server": "http://1.2.3.4:1", "proxy_password": a.protect("px")})
            app.content_affiliate.ContentStore(src / "contents.json").upsert({"title": "C", "body": "b"})
            app.content_affiliate.AffiliateLinkStore(src / "affiliate_links.json").upsert(
                {"name": "L", "base_url": "https://shopee.vn/x"}
            )
            bundle = Path(tmp) / "s.cbmsync"
            sync_core.export_e2e_sync_bundle(bundle, "secret-pass", data_root=src, decrypt_fn=a.unprotect)
            sync_core.import_e2e_sync_bundle(bundle, "secret-pass", data_root=dst, encrypt_fn=b.protect)
            got = core.ProxyStore(dst / "proxies.json").proxies[0]
            self.assertEqual(b.unprotect(got["proxy_password"]), "px")
            self.assertEqual(len(app.content_affiliate.ContentStore(dst / "contents.json").list_items()), 1)
            self.assertEqual(
                len(app.content_affiliate.AffiliateLinkStore(dst / "affiliate_links.json").list_items()), 1
            )

    def test_old_bundle_keeps_local_proxy_password_instead_of_foreign_ciphertext(self) -> None:
        a, b = Machine("A"), Machine("B")
        incoming = [
            {"id": "1", "proxy_password": a.protect("px")},
            {"id": "2", "proxy_password": a.protect("px")},
        ]
        current = [{"id": "1", "proxy_password": b.protect("mine")}]
        fixed, missing = sync_core.recover_legacy_proxy_secrets(incoming, current)
        self.assertEqual(b.unprotect(fixed[0]["proxy_password"]), "mine")
        self.assertEqual(fixed[1]["proxy_password"], "")
        self.assertEqual(missing, 1)

    def test_reloading_a_store_keeps_pulled_records_on_next_save(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for cls, name, attr in (
                (core.ProfileStore, "profiles.json", "profiles"),
                (core.ProxyStore, "proxies.json", "proxies"),
            ):
                path = Path(tmp) / name
                gui = cls(path)
                cls(path).upsert({"name": "pulled"})
                gui.load()
                gui.save()
                self.assertEqual([p["name"] for p in getattr(cls(path), attr)], ["pulled"])


class SessionLifecycleTests(unittest.TestCase):
    def test_pump_session_sees_close_events(self) -> None:
        stop = threading.Event()
        self.assertFalse(duzk_engine.pump_session(PumpOnlyContext(), stop, 0.2))
        self.assertTrue(duzk_engine.pump_session(StillOpenContext(), stop, 0.2))
        stop.set()
        self.assertFalse(duzk_engine.pump_session(StillOpenContext(), stop, 5))

    def test_proxied_worker_stops_when_user_closes_the_window(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.object(core, "PROFILE_ROOT", Path(tmp)):
            ctx = PumpOnlyContext()
            worker = _worker(Path(tmp), proxied=True)
            with patch.object(duzk_engine, "launch_persistent_context", return_value=ctx):
                worker.start()
                worker.join(6)
                alive = worker.is_alive()
                worker.stop()
                worker.join(6)
            self.assertIsNone(worker.start_error)
            self.assertFalse(alive)
            self.assertTrue(ctx.closed)

    def test_proxied_worker_gives_fill_2fa_its_secret(self) -> None:
        seen: dict = {}

        def fake(_page, _steps, **kwargs):
            seen.update(kwargs.get("variables") or {})
            return {"ok": True}

        with tempfile.TemporaryDirectory() as tmp, patch.object(core, "PROFILE_ROOT", Path(tmp)):
            worker = _worker(Path(tmp), proxied=True)
            with (
                patch.object(duzk_engine, "launch_persistent_context", return_value=StillOpenContext()),
                patch.object(app.workflow_core, "execute_playwright_workflow", fake),
            ):
                worker.start()
                try:
                    worker.submit_workflow_sync([{"action": "fill_2fa", "selector": "#x"}], {"k": "v"}, timeout=10)
                finally:
                    worker.stop()
                    worker.join(6)
        self.assertEqual(seen["account_2fa_secret"], TOTP)
        self.assertRegex(seen["otp"], r"^\d{6}$")
        self.assertEqual(seen["k"], "v")


class StoreOwnershipTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "profiles.json"
        self.browser = MagicMock()
        self.browser.start.return_value = {"ok": True}
        self.browser.get_connection.return_value = (None, None)
        self.browser.is_running.return_value = False
        self.backend = mcp.HybridBackend(
            api_config_loader=lambda: {"port": 59999, "token": "none"},
            profile_store_factory=lambda: core.ProfileStore(self.path),
            proxy_store_factory=lambda: core.ProxyStore(self.root / "proxies.json"),
            browser_manager=self.browser,
            data_root=self.root,
        )

    def _open_gui(self) -> core.ProfileStore:
        gui = core.ProfileStore(self.path)
        lock = core.AppInstanceLock(self.root / ".manager-instance.lock")
        lock.acquire()
        self.addCleanup(lock.release)
        return gui

    def test_mcp_refuses_writes_while_gui_owns_the_data(self) -> None:
        pid = self.backend.create_profile({"name": "old"})["profile"]["id"]
        self._open_gui()
        before = self.path.read_bytes()
        writes = (
            lambda: self.backend.create_profile({"name": "new"}),
            lambda: self.backend.update_profile(pid, {"name": "new"}),
            lambda: self.backend.clone_profile(pid),
            lambda: self.backend.delete_profile(pid, permanent=True),
            lambda: self.backend.create_proxy({"proxy_server": "http://1.2.3.4:1"}),
            lambda: self.backend.scan_accounts(pid),
            lambda: self.backend.sync_profile_platforms(),
            lambda: self.backend.diversify_fingerprints(force_all=True),
        )
        for write in writes:
            with self.assertRaisesRegex(RuntimeError, "Local API"):
                write()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(len(self.backend._list_all_profiles_raw()[1]), 1)

    def test_browser_still_starts_but_does_not_touch_gui_data(self) -> None:
        pid = self.backend.create_profile({"name": "old"})["profile"]["id"]
        self._open_gui()
        before = self.path.read_bytes()
        self.assertTrue(self.backend.start_profile(pid)["ok"])
        self.backend.stop_profile(pid)
        self.assertEqual(self.path.read_bytes(), before)

    def test_start_does_not_overwrite_edits_made_while_browser_was_starting(self) -> None:
        pid = self.backend.create_profile({"name": "old"})["profile"]["id"]

        def slow_start(*_a, **_k):
            core.ProfileStore(self.path).upsert({"id": pid, "name": "edited"})
            return {"ok": True}

        self.browser.start.side_effect = slow_start
        self.backend.start_profile(pid)
        saved = core.ProfileStore(self.path).get(pid)
        self.assertEqual(saved["name"], "edited")
        self.assertTrue(saved["last_opened_at"])

    def test_lock_file_left_by_a_crash_does_not_block(self) -> None:
        (self.root / ".manager-instance.lock").write_text("{}", encoding="utf-8")
        self.assertTrue(self.backend.create_profile({"name": "x"})["ok"])


class UnifiedLaunchTests(unittest.TestCase):
    def test_launch_kwargs_match_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            blocked = Path(tmp) / next(iter(core.BLOCKED_EXTENSION_IDS))
            blocked.mkdir()
            profile = {**core.default_profile(), "id": PID, "fingerprint_seed": 12345, "extensions": [str(blocked)]}
            direct = core.build_profile_launch_kwargs(profile, None, headless=True)
            proxied = core.build_profile_launch_kwargs(profile, "http://1.2.3.4:1", headless=False, debug_port=9333)
        self.assertIs(direct["profile"], profile)
        self.assertIsNone(direct["extension_paths"])
        self.assertEqual((direct["geoip"], direct["locale"]), (False, "vi-VN"))
        self.assertEqual((proxied["geoip"], proxied["locale"]), (True, None))
        self.assertIn("--remote-debugging-port=9333", proxied["args"])
        self.assertIn("--remote-debugging-address=127.0.0.1", proxied["args"])
        self.assertFalse([a for a in direct["args"] if a.startswith("--remote-debugging")])

    def test_warmup_launches_with_the_same_kwargs(self) -> None:
        captured: dict = {}

        def launch(_folder, **kwargs):
            captured.update(kwargs)
            return StillOpenContext()

        profile = {**core.default_profile(), "id": PID, "fingerprint_seed": 12345}
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(core, "PROFILE_ROOT", Path(tmp)),
            patch.object(duzk_engine, "launch_persistent_context", launch),
            patch.object(
                app.workflow_core,
                "execute_playwright_workflow",
                return_value={"ok": True},
            ),
        ):
            warmup_presets.run_cookie_robot_batch([profile], headless=True)
        self.assertEqual(captured, core.build_profile_launch_kwargs(profile, None, headless=True))

    def test_open_source_engine_pins_webrtc_to_the_proxy(self) -> None:
        flag = "--webrtc-ip-handling-policy=disable_non_proxied_udp"
        for kind, proxy, expected in (
            ("fingerprint_chromium", "http://1.2.3.4:1", True),
            ("fingerprint_chromium", None, False),
            ("chromium_legacy", "http://1.2.3.4:1", False),
        ):
            info = {"installed": True, "kind": kind, "binary_path": __file__}
            with patch.object(launcher, "resolve_browser_binary", return_value=info):
                opts = launcher.build_launch_options(
                    proxy=proxy,
                    stealth_args=False,
                    args=["--webrtc-ip-handling-policy=default_public_interface_only"] if expected else [],
                )
            self.assertEqual(flag in opts["args"], expected, kind)
            self.assertNotIn("--webrtc-ip-handling-policy=default_public_interface_only", opts["args"])


if __name__ == "__main__":
    unittest.main()
