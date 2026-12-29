from __future__ import annotations

import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import MagicMock, patch

import tests  # noqa: F401  (sets up sys.path)
import api_server
import app
import manager_core as core
import sync_core

MAIN = "hub-secret-token"
EXTENSION = "chrome-extension://" + "a" * 32
PID = "11111111-1111-4111-8111-111111111111"


class ClipperTokenTests(unittest.TestCase):
    def setUp(self) -> None:
        self.srv = api_server.LocalAPIServer(
            port=0,
            auth_token=MAIN,
            on_list=lambda: [],
            on_health_details=lambda: {"data_root": "C:/private"},
            on_affiliate_clip=lambda body: {"ok": True},
            on_list_affiliate_links=lambda **_kw: [],
        )
        self.srv.start()
        self.addCleanup(self.srv.stop)
        self.token = api_server.clipper_token(MAIN)

    def call(self, method: str, path: str, token: str = "", origin: str = "", body: dict | None = None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if origin:
            headers["Origin"] = origin
        data = None if method == "GET" else json.dumps(body or {}).encode()
        req = urllib.request.Request(self.srv.base_url + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_pairing_hands_out_the_limited_token(self) -> None:
        pin = self.srv.pairing_store.generate()["code"]
        status, data = self.call("POST", "/api/v2/affiliate/pair", body={"pin": pin})
        self.assertEqual(status, 200)
        self.assertEqual(data["extensionToken"], self.token)
        self.assertNotIn(MAIN, json.dumps(data))

    def test_limited_token_reaches_only_clipper_routes(self) -> None:
        self.assertEqual(self.call("GET", "/api/v2/health", self.token)[0], 200)
        self.assertEqual(self.call("GET", "/api/v2/affiliate/links", self.token)[0], 200)
        self.assertEqual(self.call("POST", "/api/v2/affiliate/clip", self.token)[0], 201)
        for method, path in (
            ("GET", "/api/v1/profiles"),
            ("GET", f"/api/v1/profiles/{PID}/cookies"),
            ("GET", f"/api/v2/profiles/{PID}/otp"),
            ("POST", f"/api/v1/profiles/{PID}/start"),
            ("POST", "/api/v2/affiliate/links"),
            ("POST", "/api/v2/affiliate/pair-code"),
            ("POST", "/mcp"),
        ):
            with self.subTest(path=path):
                self.assertEqual(self.call(method, path, self.token)[0], 403)

    def test_limited_token_does_not_see_health_details(self) -> None:
        self.assertNotIn("data_root", self.call("GET", "/api/v2/health", self.token)[1])
        self.assertIn("data_root", self.call("GET", "/api/v2/health", MAIN)[1])

    def test_extension_still_holding_the_main_token_must_pair_again(self) -> None:
        status, data = self.call("POST", "/api/v2/affiliate/clip", MAIN, EXTENSION)
        self.assertEqual(status, 401)
        self.assertIn("ghép đôi lại", data["error"])
        self.assertEqual(self.call("POST", "/api/v2/affiliate/clip", self.token, EXTENSION)[0], 201)

    def test_rotating_the_main_token_revokes_the_limited_one(self) -> None:
        self.srv.set_auth_token("another-token")
        self.assertEqual(self.call("GET", "/api/v2/health", self.token)[0], 401)


class ControlPortTests(unittest.TestCase):
    def setUp(self) -> None:
        self.profile = {**core.default_profile(), "id": PID, "name": "P"}
        self.gui = MagicMock()
        self.gui.workers = {}
        self.gui.runtime_state = {}
        self.gui.store.get.return_value = self.profile
        self.gui._run_on_ui_thread.side_effect = lambda fn, *a: fn()

    def open(self, **kwargs) -> int | None:
        ok = {"level": "ok", "message": ""}
        with (
            patch.object(app.core, "system_diagnostics", return_value={}),
            patch.object(app.core, "resource_guard", return_value=ok),
            patch.object(app.core, "preflight_profile", return_value={"issues": [], "score": 100}),
            patch.object(app.core, "audit"),
            patch.object(app, "BrowserWorker") as worker,
        ):
            self.assertTrue(app.CloakManager._open_profile(self.gui, self.profile, **kwargs))
        return worker.call_args.kwargs["debug_port"]

    def test_opening_by_hand_exposes_no_control_port(self) -> None:
        self.assertIsNone(self.open())

    def test_automation_gets_a_control_port(self) -> None:
        self.assertTrue(self.open(automation=True))
        self.gui.workers.clear()
        self.assertTrue(self.open(via_api=True))

    def test_reopen_waits_for_the_profile_to_close(self) -> None:
        worker = MagicMock()
        self.gui.workers[PID] = worker
        self.gui.closing = self.gui._destroyed = False
        with patch.object(app.messagebox, "askyesno", return_value=False):
            app.CloakManager._offer_control_reopen(self.gui, self.profile, worker)
        worker.stop.assert_not_called()

        with patch.object(app.messagebox, "askyesno", return_value=True):
            app.CloakManager._offer_control_reopen(self.gui, self.profile, worker)
        worker.stop.assert_called_once()
        callback = self.gui.after.call_args.args[1]
        callback()
        self.gui._open_profile.assert_not_called()
        self.gui.workers.clear()
        callback()
        self.gui._open_profile.assert_called_once_with(self.profile, automation=True)

    def test_workflow_is_refused_instead_of_silently_skipping_steps(self) -> None:
        worker = app.BrowserWorker(self.profile, {}, MagicMock())
        self.assertFalse(worker.can_automate)
        self.assertTrue(app.BrowserWorker(self.profile, {}, MagicMock(), debug_port=9333).can_automate)
        proxied = app.BrowserWorker(self.profile, {"proxy_server": "http://1.2.3.4:1"}, MagicMock())
        self.assertTrue(proxied.can_automate)

        worker.is_alive = lambda: True
        self.gui.workers[PID] = worker
        payload = {"steps": [{"action": "wait", "seconds": 1}]}
        for method in (app.CloakManager._api_workflow, app.CloakManager._api_workflow_sync):
            result = method(self.gui, PID, payload)
            self.assertEqual(result.get("status_code"), 409)
            self.assertIn("tự động hóa", result["error"])


class PasswordLengthTests(unittest.TestCase):
    def test_new_bundles_need_ten_characters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "10 ký tự"):
                core.backup_profile({"id": PID}, "123456789")
            with self.assertRaisesRegex(ValueError, "10 ký tự"):
                sync_core.export_e2e_sync_bundle(Path(tmp) / "x", "123456789", data_root=tmp)

    def test_old_bundle_with_a_short_password_still_opens(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "old.bundle"
            with patch.object(sync_core, "MIN_PASSPHRASE_LEN", 6):
                sync_core.export_e2e_sync_bundle(bundle, "abcdef", data_root=tmp)
            sync_core.import_e2e_sync_bundle(bundle, "abcdef", data_root=tmp)


if __name__ == "__main__":
    unittest.main()
