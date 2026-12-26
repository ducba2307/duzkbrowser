"""WP5 integration tests for app.py wiring, bugfixes, Live Recorder UI, and CLI."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
import http.server
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import MagicMock, patch
import urllib.error
import urllib.request

import analytics_core
import api_server
import app
import automation_scheduler
import content_affiliate
import creator_ops
import manager_core as core
import warmup_presets


@contextmanager
def _isolated_data_root():
    """Redirect all manager_core path globals to a temporary directory."""
    with tempfile.TemporaryDirectory(prefix="duzk-wp5-") as tmp_dir:
        tmp = Path(tmp_dir)
        backup_root = tmp / "backups"
        overrides = {
            "DATA_ROOT": tmp,
            "PROFILE_ROOT": tmp / "profiles",
            "TRASH_ROOT": tmp / "trash",
            "BACKUP_ROOT": backup_root,
            "BACKUP_INDEX_FILE": backup_root / "backup-index.json",
            "AUTO_BACKUP_ROOT": backup_root / "config-snapshots",
            "BROWSER_UPDATE_ROOT": backup_root / "browser-updates",
            "EXPORT_ROOT": tmp / "exports",
            "CONFIG_FILE": tmp / "profiles.json",
            "PROXY_FILE": tmp / "proxies.json",
            "TEMPLATE_FILE": tmp / "templates.json",
            "AUDIT_FILE": tmp / "activity.jsonl",
            "RUNTIME_FILE": tmp / "runtime-session.json",
            "DEFAULT_BOOKMARKS_FILE": tmp / "default-bookmarks.json",
            "duzk_fonts_dir": tmp / "fonts",
        }
        originals = {k: getattr(core, k) for k in overrides}
        default_originals = {
            core.ProfileStore.__init__: core.ProfileStore.__init__.__defaults__,
            core.ProxyStore.__init__: core.ProxyStore.__init__.__defaults__,
            core.RuntimeJournal.__init__: core.RuntimeJournal.__init__.__defaults__,
        }
        for k, v in overrides.items():
            setattr(core, k, v)
        core.ProfileStore.__init__.__defaults__ = (overrides["CONFIG_FILE"],)
        core.ProxyStore.__init__.__defaults__ = (overrides["PROXY_FILE"],)
        core.RuntimeJournal.__init__.__defaults__ = (overrides["RUNTIME_FILE"],)
        core.ensure_dirs()
        try:
            yield tmp
        finally:
            for fn, defs in default_originals.items():
                fn.__defaults__ = defs
            for k, v in originals.items():
                setattr(core, k, v)


def _create_test_manager() -> app.CloakManager:
    ui_theme = app.ui_theme
    tm = ui_theme.ThemeManager(
        mode=ui_theme.DEFAULT_MODE,
        prefs_path=core.DATA_ROOT / "ui-prefs.json",
    )
    user = app.personal_user()
    core.set_audit_actor(user["username"])
    mgr = app.CloakManager(user, personal_mode=True, enable_recovery=False, theme_manager=tm)
    mgr.withdraw()
    return mgr


def _pump_http_request(
    mgr: app.CloakManager,
    url: str,
    *,
    method: str = "GET",
    body: dict | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 8.0,
) -> tuple[int, dict | None]:
    req_headers = dict(headers or {})
    data: bytes | None = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _do_req() -> tuple[int, dict | None]:
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8")
            return err.code, json.loads(raw) if raw else None

    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(_do_req)
        deadline = time.monotonic() + timeout + 1.0

        def _poll() -> None:
            if fut.done() or time.monotonic() >= deadline:
                mgr.quit()
                return
            mgr.after(15, _poll)

        mgr.after(15, _poll)
        mgr.mainloop()
        return fut.result(timeout=1.0)


class _FakeFrame:
    def __init__(self, url: str, parent_frame=None) -> None:
        self.url = url
        self.parent_frame = parent_frame


class _FakeRecorderPage:
    def __init__(self) -> None:
        self.url = "https://example.com/"
        self.bindings: dict[str, object] = {}
        self.init_scripts: list[str] = []
        self.listeners: dict[str, list[object]] = {}
        self.main_frame = _FakeFrame(self.url)

    def expose_binding(self, name: str, cb) -> None:
        self.bindings[name] = cb

    def add_init_script(self, script: str) -> None:
        self.init_scripts.append(script)

    def evaluate(self, _script: str, _arg=None):
        return {"ok": True}

    def on(self, evt: str, fn) -> None:
        self.listeners.setdefault(evt, []).append(fn)

    def remove_listener(self, evt: str, fn) -> None:
        if evt in self.listeners and fn in self.listeners[evt]:
            self.listeners[evt].remove(fn)

    def wait_for_timeout(self, _ms: int) -> None:
        time.sleep(0.02)


class TestProbeWsEndpointProxyBypass(unittest.TestCase):
    def test_probe_ws_endpoint_bypasses_system_proxy(self) -> None:
        class _VersionHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:
                return

            def do_GET(self) -> None:
                payload = json.dumps(
                    {"webSocketDebuggerUrl": "ws://127.0.0.1:0/devtools/browser/test-id"}
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _VersionHandler)
        port = int(httpd.server_address[1])
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            with patch.dict(
                os.environ,
                {"HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9"},
            ), patch.object(
                urllib.request,
                "urlopen",
                side_effect=AssertionError("Must not call global urlopen() which uses system proxies"),
            ):
                ws = app.BrowserWorker._probe_ws_endpoint(port, timeout=2.0)
            self.assertEqual(ws, "ws://127.0.0.1:0/devtools/browser/test-id")
        finally:
            httpd.shutdown()
            httpd.server_close()


class TestPollWarmupAndAutomationSchedule(unittest.TestCase):
    def test_poll_warmup_schedule_platform_filter_worker_reset_and_automation_dispatch(self) -> None:
        try:
            with _isolated_data_root() as tmp:
                mgr = _create_test_manager()
                try:
                    p_tiktok = mgr.store.upsert({"name": "TK Account", "platform": "TikTok", "account_status": "Live"})
                    mgr.store.upsert({"name": "FB Account", "platform": "Facebook", "account_status": "Live"})

                    sched_store = creator_ops.WarmupScheduleStore(tmp / "warmup_schedule.json")
                    sched_store.save(
                        {
                            "enabled": True,
                            "daily_time": "00:00",
                            "platform_filter": "TikTok",
                            "max_profiles_per_run": 5,
                            "concurrency": 1,
                            "headless": True,
                        }
                    )

                    auto_store = automation_scheduler.AutomationScheduleStore(tmp / "automation_schedules.json")
                    due_sched = auto_store.upsert(
                        {
                            "name": "Due Cookie Robot",
                            "enabled": True,
                            "trigger_type": "interval_minutes",
                            "interval_minutes": 15,
                            "target_type": "cookie_robot",
                            "target_id": "preset-cookie-robot-vn",
                            "profile_ids": [p_tiktok["id"]],
                        }
                    )

                    captured_selected: list[list[str]] = []
                    gate = threading.Event()
                    worker_started = threading.Event()

                    class _FakeWarmupDlg:
                        def __init__(self, _parent, _store, _proxy_store, *, selected_ids=None, **_kw):
                            captured_selected.append(list(selected_ids or []))
                            self.only_selected_var = MagicMock()
                            self.concurrency_var = MagicMock()
                            self.headless_var = MagicMock()
                            self._running = False

                        def _refresh_queue(self) -> None:
                            return

                        def _start_queue(self) -> None:
                            self._running = True

                            def _bg() -> None:
                                worker_started.set()
                                gate.wait(timeout=3.0)
                                self._running = False

                            threading.Thread(target=_bg, daemon=True).start()

                    dispatched: list[dict] = []
                    sched_done = threading.Event()

                    def _fake_run_scheduled_target(schedule, **_kwargs):
                        dispatched.append(dict(schedule))
                        sched_done.set()
                        return {
                            "ok": True,
                            "target_type": schedule["target_type"],
                            "summary": "Cookie Robot: 1/1 OK",
                        }

                    with patch.object(app, "WarmupQueueDialog", _FakeWarmupDlg), patch.object(
                        creator_ops, "run_scheduled_target", side_effect=_fake_run_scheduled_target
                    ):
                        mgr._poll_warmup_schedule()
                        self.assertEqual(captured_selected, [[p_tiktok["id"]]])
                        self.assertTrue(worker_started.wait(timeout=2.0))
                        # Must NOT reset prematurely before background work completes
                        self.assertTrue(mgr._auto_warmup_running)

                        gate.set()
                        if mgr._auto_warmup_thread is not None:
                            mgr._auto_warmup_thread.join(timeout=3.0)
                        self.assertFalse(mgr._auto_warmup_running)

                        self.assertTrue(sched_done.wait(timeout=3.0))
                        # Wait briefly for mark_ran() to persist right after run_scheduled_target returns
                        deadline = time.monotonic() + 2.0
                        updated = None
                        while time.monotonic() < deadline:
                            auto_store.load()
                            updated = auto_store.get(due_sched["id"])
                            if updated and updated.get("run_count", 0) >= 1:
                                break
                            time.sleep(0.02)

                        self.assertEqual(len(dispatched), 1)
                        self.assertEqual(dispatched[0]["id"], due_sched["id"])
                        self.assertIsNotNone(updated)
                        assert updated is not None
                        self.assertEqual(updated["run_count"], 1)
                        self.assertEqual(updated["last_status"], "ok")
                finally:
                    mgr.closing = True
                    mgr.destroy()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")


class TestAppApiIntegration(unittest.TestCase):
    def test_affiliate_clip_metadata_and_all_15_v2_callbacks(self) -> None:
        try:
            with _isolated_data_root() as tmp:
                mgr = _create_test_manager()
                try:
                    prof = mgr.store.upsert(
                        {"name": "Creator 01", "platform": "TikTok", "account_status": "Live"}
                    )
                    pid = prof["id"]
                    port = mgr._start_api_server(port=0)
                    self.assertGreater(port, 0)
                    assert mgr.api_server is not None
                    base = mgr.api_server.base_url
                    tok = mgr.api_server.auth_token
                    hdrs = {"Authorization": f"Bearer {tok}"}

                    # 1) _api_affiliate_clip preserves metadata + structured fields
                    clip_payload = {
                        "name": "Tai nghe Bluetooth Pro",
                        "network": "Shopee",
                        "platform": "TikTok",
                        "affiliate_url": "https://shope.ee/test-deal",
                        "default_utm_campaign": "camp_dec",
                        "niche_id": "tech-audio",
                        "template_id": "tpl-hook-01",
                        "price": 349000,
                        "commission_rate": 0.12,
                        "sales_volume": 1850,
                        "image_urls": ["https://img.example.com/1.jpg", "https://img.example.com/2.jpg"],
                        "video_urls": ["https://vid.example.com/1.mp4"],
                        "product_facts": ["Pin 40h", "ANC chống ồn"],
                        "external_id": "sp-998877",
                        "metadata": {"shop_id": "shop-42", "currency": "VND"},
                    }
                    st, clip_res = _pump_http_request(
                        mgr, f"{base}/api/v2/affiliate/clip", method="POST", body=clip_payload, headers=hdrs
                    )
                    self.assertEqual(st, 201)
                    assert clip_res is not None
                    for store_rec in (clip_res["link"], clip_res["content"]):
                        meta = store_rec["metadata"]
                        self.assertEqual(meta["niche_id"], "tech-audio")
                        self.assertEqual(meta["template_id"], "tpl-hook-01")
                        self.assertEqual(meta["price"], 349000)
                        self.assertEqual(meta["commission_rate"], 0.12)
                        self.assertEqual(meta["sales_volume"], 1850)
                        self.assertEqual(meta["image_urls"], ["https://img.example.com/1.jpg", "https://img.example.com/2.jpg"])
                        self.assertEqual(meta["video_urls"], ["https://vid.example.com/1.mp4"])
                        self.assertEqual(meta["product_facts"], ["Pin 40h", "ANC chống ồn"])
                        self.assertEqual(meta["external_id"], "sp-998877")
                        self.assertEqual(meta["shop_id"], "shop-42")

                    # 2) Affiliate links list + upsert
                    st, d = _pump_http_request(
                        mgr, f"{base}/api/v2/affiliate/links?network=Shopee", headers=hdrs
                    )
                    self.assertEqual((st, d["count"]), (200, 1))
                    st, d = _pump_http_request(
                        mgr,
                        f"{base}/api/v2/affiliate/links",
                        method="POST",
                        body={"name": "Micro Thu Am", "network": "TikTok Shop", "base_url": "https://shop.tiktok.com/a"},
                        headers=hdrs,
                    )
                    self.assertEqual((st, d["link"]["network"]), (201, "TikTok Shop"))

                    # 3) Contents list + upsert
                    st, d = _pump_http_request(
                        mgr, f"{base}/api/v2/contents?platform=TikTok", headers=hdrs
                    )
                    self.assertEqual((st, d["count"]), (200, 1))
                    st, d = _pump_http_request(
                        mgr,
                        f"{base}/api/v2/contents",
                        method="POST",
                        body={"title": "Video Hook", "platform": "YouTube", "caption_template": "Test"},
                        headers=hdrs,
                    )
                    self.assertEqual((st, d["content"]["platform"]), (201, "YouTube"))

                    # 4) Analytics collect + insights
                    def _fake_collect_batch(targets, *, store=None, **_kw):
                        snap = store.record_snapshot(
                            profile_id=pid,
                            profile_name="Creator 01",
                            platform="TikTok",
                            followers=4200,
                            views=60000,
                            likes=3600,
                            videos=18,
                        )
                        return {
                            "ok": True,
                            "total": len(targets),
                            "ok_count": len(targets),
                            "failed_count": 0,
                            "skipped_count": 0,
                            "snapshots": [snap],
                        }

                    with patch.object(analytics_core, "collect_batch_channel_metrics", side_effect=_fake_collect_batch):
                        st, d = _pump_http_request(
                            mgr,
                            f"{base}/api/v2/analytics/collect",
                            method="POST",
                            body={"profile_ids": [pid], "platform": "TikTok"},
                            headers=hdrs,
                        )
                        self.assertEqual((st, d["ok_count"]), (200, 1))

                    st, d = _pump_http_request(mgr, f"{base}/api/v2/analytics/insights", headers=hdrs)
                    self.assertEqual((st, d["totals"]["followers"]), (200, 4200))

                    # 5) Campaigns plan + run
                    st, d_camp = _pump_http_request(
                        mgr,
                        f"{base}/api/v2/campaigns",
                        method="POST",
                        body={
                            "name": "Seed Integration",
                            "platform": "TikTok",
                            "profile_ids": [pid],
                            "target_urls": ["https://tiktok.com/@a/video/1"],
                            "caption_template": "Xem ngay {{affiliate_url}}",
                            "affiliate_base_url": "https://shope.ee/test-deal",
                        },
                        headers=hdrs,
                    )
                    self.assertEqual(st, 201)
                    cid = d_camp["campaign"]["id"]

                    st, d_plan = _pump_http_request(
                        mgr, f"{base}/api/v2/campaigns/{cid}/plan", headers=hdrs
                    )
                    self.assertEqual((st, d_plan["planned_count"]), (200, 1))

                    with patch.object(
                        creator_ops,
                        "run_campaign_tasks",
                        return_value={"ok": True, "campaign_id": cid, "total": 1, "ok_count": 1, "failed_count": 0, "skipped_count": 0},
                    ):
                        st, d_run = _pump_http_request(
                            mgr, f"{base}/api/v2/campaigns/{cid}/run", method="POST", body={"auto_submit": False}, headers=hdrs
                        )
                        self.assertEqual((st, d_run["ok_count"]), (200, 1))

                    # 6) Cookie robot run
                    with patch.object(
                        warmup_presets,
                        "run_cookie_robot_batch",
                        return_value={
                            "ok": 1,
                            "failed": 0,
                            "skipped": 0,
                            "total": 1,
                            "stopped": False,
                            "preset_id": "preset-cookie-robot-vn",
                            "preset_name": "Cookie Robot VN",
                            "results": [],
                        },
                    ):
                        st, d_cr = _pump_http_request(
                            mgr,
                            f"{base}/api/v2/cookie-robot/run",
                            method="POST",
                            body={"profile_ids": [pid], "preset_id": "preset-cookie-robot-vn"},
                            headers=hdrs,
                        )
                        self.assertEqual((st, d_cr["ok"], d_cr["succeeded"]), (200, True, 1))

                    # 7) Schedules upsert, list, run, delete
                    st, d_sup = _pump_http_request(
                        mgr,
                        f"{base}/api/v2/schedules",
                        method="POST",
                        body={
                            "name": "API Cron Job",
                            "trigger_type": "cron",
                            "cron": "0 9 * * *",
                            "target_type": "cookie_robot",
                            "target_id": "preset-cookie-robot-vn",
                            "profile_ids": [pid],
                        },
                        headers=hdrs,
                    )
                    self.assertEqual(st, 201)
                    sid = d_sup["schedule"]["id"]

                    st, d_slist = _pump_http_request(
                        mgr, f"{base}/api/v2/schedules?target_type=cookie_robot", headers=hdrs
                    )
                    self.assertEqual((st, d_slist["count"]), (200, 1))

                    with patch.object(
                        creator_ops,
                        "run_scheduled_target",
                        return_value={"ok": True, "target_type": "cookie_robot", "summary": "Cookie Robot: 1/1 OK"},
                    ):
                        st, d_srun = _pump_http_request(
                            mgr, f"{base}/api/v2/schedules/{sid}/run", method="POST", body={}, headers=hdrs
                        )
                        self.assertEqual((st, d_srun["ok"], d_srun["schedule"]["run_count"]), (200, True, 1))

                    st, d_sdel = _pump_http_request(
                        mgr, f"{base}/api/v2/schedules/{sid}", method="DELETE", headers=hdrs
                    )
                    self.assertEqual((st, d_sdel["removed"]), (200, True))

                    # 8) Profile publish
                    st, d_pub = _pump_http_request(
                        mgr,
                        f"{base}/api/v2/profiles/{pid}/publish",
                        method="POST",
                        body={
                            "platform": "TikTok Studio",
                            "caption_template": "Check {san pham|deal hot}!",
                            "affiliate_base_url": "https://shope.ee/test-deal",
                            "open_in_browser": False,
                        },
                        headers=hdrs,
                    )
                    self.assertEqual((st, d_pub["platform"], d_pub["profile_id"]), (200, "TikTok Studio", pid))
                    self.assertIn("https://shope.ee/test-deal", d_pub["tracked_url"])

                    # 9) Profile health check over active worker CDP
                    fake_worker = MagicMock()
                    fake_worker.is_alive.return_value = True
                    fake_worker.debug_port = 9333
                    fake_worker.ws_endpoint = "ws://127.0.0.1:9333/devtools/browser/abc"
                    mgr.workers[pid] = fake_worker

                    fake_ctx = MagicMock()
                    fake_ctx.pages = [_FakeRecorderPage()]
                    fake_browser = MagicMock()
                    fake_browser.contexts = [fake_ctx]
                    fake_pw_cm = MagicMock()
                    fake_pw_cm.__enter__.return_value.chromium.connect_over_cdp.return_value = fake_browser

                    with patch("playwright.sync_api.sync_playwright", return_value=fake_pw_cm), patch.object(
                        creator_ops,
                        "check_page_health_playwright",
                        return_value={
                            "status": "Checkpoint",
                            "suggested_account_status": "Checkpoint",
                            "reason": "URL checkpoint Facebook",
                            "signals": ["URL checkpoint Facebook"],
                            "url": "https://facebook.com/checkpoint",
                            "platform": "TikTok",
                        },
                    ):
                        st, d_hlth = _pump_http_request(
                            mgr,
                            f"{base}/api/v2/profiles/{pid}/health",
                            method="POST",
                            body={"platform": "TikTok", "auto_update_status": True},
                            headers=hdrs,
                        )
                        self.assertEqual((st, d_hlth["status"], d_hlth["profile_id"]), (200, "Checkpoint", pid))
                    self.assertEqual(mgr.store.get(pid)["account_status"], "Checkpoint")
                    mgr.workers.pop(pid, None)
                finally:
                    mgr.closing = True
                    mgr.destroy()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")


class TestSafeWorkflowDialogAndCli(unittest.TestCase):
    def test_safe_workflow_dialog_live_recorder_schedule_and_safe_workflow_wiring(self) -> None:
        try:
            with _isolated_data_root() as tmp:
                mgr = _create_test_manager()
                try:
                    prof = mgr.store.upsert({"name": "Recorder Profile", "platform": "TikTok"})
                    pid = prof["id"]

                    # Verify default signature preserves test_wave4_gui compatibility
                    dlg_plain = app.SafeWorkflowDialog(mgr, "Plain")
                    try:
                        self.assertIsNone(dlg_plain.debug_port)
                        self.assertIsNone(dlg_plain.ws_endpoint)
                        self.assertIsNone(dlg_plain.target_profile)
                        self.assertEqual(str(dlg_plain.record_start_btn.cget("state")), "disabled")
                        self.assertTrue(hasattr(dlg_plain, "schedule_btn"))
                    finally:
                        dlg_plain.destroy()

                    # Verify CDP-enabled SafeWorkflowDialog records events and loads steps via stop_and_export()
                    fake_page = _FakeRecorderPage()
                    fake_ctx = MagicMock()
                    fake_ctx.pages = [fake_page]
                    fake_browser = MagicMock()
                    fake_browser.contexts = [fake_ctx]
                    fake_pw_cm = MagicMock()
                    fake_pw_cm.__enter__.return_value.chromium.connect_over_cdp.return_value = fake_browser

                    dlg = app.SafeWorkflowDialog(
                        mgr,
                        prof["name"],
                        batch_count=1,
                        target_profile=prof,
                        debug_port=9444,
                        ws_endpoint="ws://127.0.0.1:9444/devtools/browser/rec",
                    )
                    try:
                        self.assertEqual(dlg.debug_port, 9444)
                        self.assertEqual(dlg.ws_endpoint, "ws://127.0.0.1:9444/devtools/browser/rec")
                        self.assertEqual(dlg.target_profile["id"], pid)
                        self.assertEqual(str(dlg.record_start_btn.cget("state")), "normal")

                        with patch("playwright.sync_api.sync_playwright", return_value=fake_pw_cm):
                            dlg._start_cdp_recording()
                            assert dlg._recorder_ready_event is not None
                            self.assertTrue(dlg._recorder_ready_event.wait(timeout=3.0))
                            fake_page.bindings["__duzkRecordAction"](
                                {"page": fake_page}, {"action": "click", "selector": "#btn-go"}
                            )
                            fake_page.bindings["__duzkRecordAction"](
                                {"page": fake_page},
                                {"action": "input", "selector": "#pwd", "text": "secret123", "field_type": "password"},
                            )
                            dlg._stop_cdp_recording()

                        self.assertEqual(
                            dlg.steps,
                            [
                                {"action": "click", "selector": "#btn-go"},
                                {"action": "type", "selector": "#pwd", "text": "{{password}}"},
                            ],
                        )
                        self.assertEqual(len(dlg.step_tree.get_children()), 2)

                        saved_sched = dlg._save_automation_schedule(
                            name="Recorded Daily Flow",
                            trigger_type="daily",
                            daily_time="08:30",
                            headless=True,
                        )
                        sched_store = automation_scheduler.AutomationScheduleStore(
                            tmp / "automation_schedules.json"
                        )
                        reloaded = sched_store.get(saved_sched["id"])
                        self.assertIsNotNone(reloaded)
                        assert reloaded is not None
                        self.assertEqual(reloaded["target_type"], "workflow")
                        self.assertEqual(reloaded["profile_ids"], [pid])
                        self.assertEqual(reloaded["params"]["steps"], dlg.steps)
                    finally:
                        dlg.destroy()

                    # Verify CloakManager._safe_workflow passes active debug_port/ws_endpoint + target_profile
                    fake_worker = MagicMock()
                    fake_worker.is_alive.return_value = True
                    fake_worker.debug_port = 9555
                    fake_worker.ws_endpoint = "ws://127.0.0.1:9555/devtools/browser/live"
                    mgr.workers[pid] = fake_worker
                    mgr._refresh(pid)
                    mgr.tree.selection_set(pid)

                    passed_kwargs: dict = {}

                    class _CapturingWorkflowDlg:
                        def __init__(self, _parent, _name, **kwargs):
                            passed_kwargs.update(kwargs)
                            self.result = None
                            self.variables_rows = []

                    with patch.object(app, "SafeWorkflowDialog", _CapturingWorkflowDlg), patch.object(
                        mgr, "wait_window", lambda _d: None
                    ):
                        mgr._safe_workflow()

                    self.assertEqual(passed_kwargs.get("debug_port"), 9555)
                    self.assertEqual(passed_kwargs.get("ws_endpoint"), "ws://127.0.0.1:9555/devtools/browser/live")
                    self.assertEqual(passed_kwargs.get("target_profile", {}).get("id"), pid)
                    mgr.workers.pop(pid, None)
                finally:
                    mgr.closing = True
                    mgr.destroy()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")

    def test_install_mcp_cli_antigravity_dry_run_and_http_workspace(self) -> None:
        app_path = Path(app.__file__).resolve()
        proc = subprocess.run(
            [sys.executable, str(app_path), "--install-mcp", "antigravity", "--dry-run"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["dry_run"])
        self.assertEqual(payload["client"], "antigravity")
        self.assertEqual(payload["transport"], "stdio")
        self.assertIn("duzkbrowser", payload["config"]["mcpServers"])

        with tempfile.TemporaryDirectory() as tmp:
            proc_http = subprocess.run(
                [
                    sys.executable,
                    str(app_path),
                    "--install-mcp",
                    "claude_code",
                    "--http",
                    "--dry-run",
                    "--workspace",
                    tmp,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=20,
                check=False,
            )
            self.assertEqual(proc_http.returncode, 0, proc_http.stderr)
            http_payload = json.loads(proc_http.stdout)
            self.assertTrue(http_payload["dry_run"])
            self.assertEqual(http_payload["transport"], "http")
            self.assertEqual(Path(http_payload["path"]), Path(tmp) / ".mcp.json")
            self.assertIn("duzkbrowser-http", http_payload["config"]["mcpServers"])
            self.assertFalse((Path(tmp) / ".mcp.json").exists())


class TestCloakManagerDestroyTeardown(unittest.TestCase):
    def test_destroy_with_open_proxy_dialog_and_child_after_callbacks_exits_cleanly(self) -> None:
        try:
            with _isolated_data_root() as tmp:
                proxy_store = core.ProxyStore(tmp / "proxies.json")
                proxy_store.upsert(
                    {
                        "name": "Proxy Regression",
                        "proxy_server": "http://127.0.0.1:8199",
                        "proxy_username": "",
                        "proxy_password": "",
                    }
                )
                mgr = _create_test_manager()
                callback_errors: list[tuple[type, BaseException]] = []
                mgr.report_callback_exception = lambda exc, val, _tb: callback_errors.append((exc, val))  # type: ignore[method-assign]
                holder: dict[str, object] = {}

                def _open_children() -> None:
                    dlg = app.ProxyManagerDialog(mgr, proxy_store)
                    dlg.withdraw()
                    extra_child = tk.Toplevel(mgr)
                    extra_child.withdraw()
                    extra_child.after(5000, lambda: None)
                    holder["dlg"] = dlg
                    holder["extra_child"] = extra_child

                mgr.after(20, _open_children)
                mgr.after(280, mgr.destroy)
                mgr.after(4000, mgr.quit)
                started = time.monotonic()
                mgr.mainloop()
                elapsed = time.monotonic() - started

                self.assertEqual(callback_errors, [])
                self.assertTrue(mgr.closing)
                self.assertTrue(mgr._destroyed)
                self.assertLess(elapsed, 3.0)
                dlg = holder.get("dlg")
                self.assertIsNotNone(dlg)
                assert isinstance(dlg, app.ProxyManagerDialog)
                self.assertTrue(dlg.closing)
                self.assertTrue(dlg._destroyed)
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")

    def test_direct_destroy_and_poll_guards_when_closing(self) -> None:
        try:
            with _isolated_data_root() as tmp:
                proxy_store = core.ProxyStore(tmp / "proxies.json")
                mgr = _create_test_manager()
                proxy_dlg = app.ProxyManagerDialog(mgr, proxy_store)
                proxy_dlg.withdraw()
                running_dlg = app.RunningDialog(
                    mgr,
                    lambda: [],
                    lambda _pid: "Sẵn sàng",
                    lambda _pid: None,
                    lambda: {},
                )
                running_dlg.withdraw()
                child = tk.Toplevel(mgr)
                child.withdraw()
                child.after(5000, lambda: None)
                mgr.update_idletasks()
                self.assertTrue(mgr.tk.splitlist(mgr.tk.call("after", "info")))

                mgr.destroy()
                mgr.destroy()

                self.assertTrue(mgr.closing)
                self.assertTrue(mgr._destroyed)
                self.assertTrue(proxy_dlg.closing)
                self.assertTrue(running_dlg.closing)

                mgr._poll_events()
                mgr._poll_resources()
                mgr._poll_warmup_schedule()
                mgr._update_readiness()
                mgr._maybe_autostart_api()
                mgr._show_config_recovery()
                mgr._offer_session_recovery()
                proxy_dlg._poll()
                running_dlg._refresh()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")

    def test_profile_natural_and_default_ordering(self) -> None:
        raw = [
            {"name": "C1", "group": "Cá nhân", "pinned": False},
            {"name": "Profile 23", "group": "Cá nhân", "pinned": False},
            {"name": "Profile 10", "group": "10 Profile cá nhân", "pinned": False},
            {"name": "Alpha", "group": "G1", "pinned": False},
            {"name": "Profile 2", "group": "Cá nhân", "pinned": False},
            {"name": "Profile 0", "group": "Cá nhân", "pinned": False},
            {"name": "Profile 01", "group": "10 Profile cá nhân", "pinned": False},
            {"name": "Beta", "group": "G2", "pinned": True},
        ]
        ordered = [p["name"] for p in sorted(raw, key=app._default_profile_sort_key)]
        self.assertEqual(
            ordered,
            ["Beta", "Profile 0", "Profile 01", "Profile 2", "Profile 10", "Profile 23", "Alpha", "C1"],
        )
        by_name = [p["name"] for p in sorted(raw, key=lambda p: app._natural_sort_key(p["name"]))]
        self.assertEqual(
            by_name,
            ["Alpha", "Beta", "C1", "Profile 0", "Profile 01", "Profile 2", "Profile 10", "Profile 23"],
        )


if __name__ == "__main__":
    unittest.main()
