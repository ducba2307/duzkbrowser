"""Unit & integration tests for WP2 Automation Velocity:
- LiveCdpActionRecorder (duzk_engine/session_tools.py)
- cookie_robot_presets & run_cookie_robot_batch (warmup_presets.py)
- AutomationScheduleStore & 5-field cron matcher (automation_scheduler.py)
- run_scheduled_target dispatcher (creator_ops.py)
- Existing guardrail invariants (SUPPORTED_ACTIONS=24, builtin_presets=17, social_warmup_presets=12)
"""

from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch
import uuid

import analytics_core
import automation_scheduler as sched_mod
import creator_ops
import duzk_engine
from duzk_engine import session_tools
import manager_core as core
import warmup_presets
import workflow_core


class TestGuardrailInvariants(unittest.TestCase):
    def test_counts_and_campaign_rate_limits_preserved(self) -> None:
        self.assertEqual(len(workflow_core.SUPPORTED_ACTIONS), 25)
        self.assertIn("fill_2fa", workflow_core.SUPPORTED_ACTIONS)
        self.assertEqual(len(workflow_core.builtin_presets()), 17)
        self.assertEqual(len(warmup_presets.social_warmup_presets()), 12)

        with tempfile.TemporaryDirectory() as tmp:
            cstore = creator_ops.CampaignStore(Path(tmp) / "campaigns.json")
            saved = cstore.upsert(
                {
                    "name": "Guardrail Check",
                    "platform": "Facebook",
                    "target_urls": ["https://fb.com/post/1"],
                    "caption_template": "Hi",
                    "min_interval_seconds": 120,
                    "max_daily_posts": 7,
                }
            )
            self.assertEqual(saved["min_interval_seconds"], 120)
            self.assertEqual(saved["max_daily_posts"], 7)


class _FakeFrame:
    def __init__(self, url: str, parent_frame: "_FakeFrame | None" = None) -> None:
        self.url = url
        self.parent_frame = parent_frame


class _FakePlaywrightPage:
    def __init__(self) -> None:
        self.bindings: dict[str, object] = {}
        self.init_scripts: list[str] = []
        self.evaluated: list[str] = []
        self.listeners: dict[str, list[object]] = {}
        self.main_frame = _FakeFrame("https://example.com/")
        self.fail_duplicate_binding = True

    def expose_binding(self, name: str, callback) -> None:
        if self.fail_duplicate_binding and name in self.bindings:
            raise RuntimeError(f'Function "{name}" has been already registered')
        self.bindings[name] = callback

    def add_init_script(self, script: str) -> None:
        self.init_scripts.append(script)

    def evaluate(self, script: str) -> None:
        self.evaluated.append(script)

    def on(self, event: str, handler) -> None:
        self.listeners.setdefault(event, []).append(handler)

    def remove_listener(self, event: str, handler) -> None:
        items = self.listeners.get(event, [])
        if handler in items:
            items.remove(handler)

    def trigger_binding(self, name: str, payload: dict) -> None:
        cb = self.bindings[name]
        cb({"page": self, "frame": self.main_frame}, payload)  # type: ignore[operator]

    def trigger_nav(self, frame: _FakeFrame) -> None:
        for handler in list(self.listeners.get("framenavigated", [])):
            handler(frame)  # type: ignore[operator]


class TestLiveCdpActionRecorder(unittest.TestCase):
    def test_attach_capture_mask_coalesce_detach_and_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            page = _FakePlaywrightPage()
            rec = session_tools.LiveCdpActionRecorder(Path(tmp) / "rec_live", name="login-demo")

            self.assertTrue(rec.attach(page))
            self.assertFalse(rec.attach(page))
            self.assertTrue(rec.is_attached)
            self.assertIn("__duzkRecordAction", page.bindings)
            self.assertEqual(len(page.init_scripts), 1)
            self.assertIn("expose_binding"[:0], "")  # sanity
            self.assertIn("__duzkRecordAction", page.init_scripts[0])
            self.assertEqual(len(page.listeners.get("framenavigated", [])), 1)

            # Navigation on main frame scrubs secrets; subframes and about:blank are ignored
            page.trigger_nav(_FakeFrame("about:blank", parent_frame=None))
            page.trigger_nav(_FakeFrame("https://iframe.ads.example/widget", parent_frame=page.main_frame))
            page.trigger_nav(_FakeFrame("https://app.example.com/login?code=SECRET99&tab=main", parent_frame=None))
            # Consecutive duplicate URL ignored
            page.trigger_nav(_FakeFrame("https://app.example.com/login?code=OTHER&tab=main", parent_frame=None))

            # Incremental input typing coalesces on same selector
            page.trigger_binding(
                "__duzkRecordAction",
                {"action": "input", "selector": "#email", "text": "al", "field_type": "email", "url": "https://app.example.com/login"},
            )
            page.trigger_binding(
                "__duzkRecordAction",
                {"action": "input", "selector": "#email", "text": "alice@example.com", "field_type": "email", "url": "https://app.example.com/login"},
            )
            # Sensitive password field & secret selector masked via WorkflowActionRecorder._is_sensitive_field
            page.trigger_binding(
                "__duzkRecordAction",
                {"action": "input", "selector": "input[name='pwd']", "text": "TopSecret!99", "field_type": "password"},
            )
            page.trigger_binding(
                "__duzkRecordAction",
                {"action": "input", "selector": "#otp_secret", "text": "123456", "field_type": "text"},
            )
            # <select> change, click, key press
            page.trigger_binding(
                "__duzkRecordAction",
                {"action": "select_option", "selector": "select#country", "value": "vn", "label": "Vietnam"},
            )
            page.trigger_binding(
                "__duzkRecordAction",
                {"action": "click", "selector": "button[type='submit']", "text": "Sign in"},
            )
            page.trigger_binding(
                "__duzkRecordAction",
                {"action": "press", "selector": "button[type='submit']", "key": "Enter"},
            )

            events = rec.get_events()
            self.assertEqual(len(events), 8)
            self.assertIn("code=REDACTED", events[0]["url"])
            self.assertNotIn("SECRET99", events[0]["url"])
            self.assertEqual(events[3]["text"], "***REDACTED***")
            self.assertTrue(events[3]["redacted"])
            self.assertEqual(events[4]["text"], "***REDACTED***")
            self.assertTrue(events[4]["redacted"])

            steps = rec.get_steps()
            self.assertEqual(steps, rec.to_workflow_steps())
            validated = workflow_core.validate_workflow_steps(steps)
            self.assertEqual(len(validated), 7)  # two #email inputs coalesced into 1
            self.assertEqual(validated[0], {"action": "goto", "url": "https://app.example.com/login?code=REDACTED&tab=main"})
            self.assertEqual(validated[1], {"action": "type", "selector": "#email", "text": "alice@example.com"})
            self.assertEqual(validated[2], {"action": "type", "selector": "input[name='pwd']", "text": "{{password}}"})
            self.assertEqual(validated[3], {"action": "type", "selector": "#otp_secret", "text": "{{password}}"})
            self.assertEqual(validated[4], {"action": "select_option", "selector": "select#country", "value": "vn"})
            self.assertEqual(validated[5], {"action": "click", "selector": "button[type='submit']"})
            self.assertEqual(validated[6], {"action": "press", "key": "Enter"})

            exported = rec.stop_and_export()
            self.assertTrue(exported["ok"])
            self.assertFalse(rec.is_attached)
            self.assertEqual(exported["steps_count"], 7)
            self.assertTrue(Path(exported["steps_path"]).is_file())
            self.assertEqual(len(page.listeners.get("framenavigated", [])), 0)

            # Events emitted after detach are ignored
            page.trigger_binding("__duzkRecordAction", {"action": "click", "selector": "#late"})
            self.assertEqual(len(rec.get_events()), 8)

            # Re-attaching a new recorder on the same page succeeds even if binding was already registered
            rec2 = session_tools.LiveCdpActionRecorder(Path(tmp) / "rec_live_2", name="second-run")
            self.assertTrue(rec2.attach(page))
            page.trigger_binding("__duzkRecordAction", {"action": "click", "selector": "#btn-next"})
            self.assertEqual(len(rec2.get_events()), 1)
            self.assertEqual(rec2.to_workflow_steps(), [{"action": "click", "selector": "#btn-next"}])
            rec2.detach()

    def test_select_option_falls_back_to_label(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            page = _FakePlaywrightPage()
            rec = session_tools.LiveCdpActionRecorder(Path(tmp) / "rec_sel", name="sel")
            rec.attach(page)
            page.trigger_binding(
                "__duzkRecordAction",
                {"action": "select_option", "selector": "select#tier", "value": "", "label": "Pro"},
            )
            steps = workflow_core.validate_workflow_steps(rec.to_workflow_steps())
            self.assertEqual(steps, [{"action": "select_option", "selector": "select#tier", "label": "Pro"}])
            rec.detach()


class TestCookieRobotPresetsAndBatchRunner(unittest.TestCase):
    def test_cookie_robot_presets_structure_and_copy_safety(self) -> None:
        presets = warmup_presets.cookie_robot_presets()
        self.assertGreaterEqual(len(presets), 3)
        ids = [p["id"] for p in presets]
        self.assertIn("preset-cookie-robot-vn", ids)
        self.assertIn("preset-cookie-robot-global", ids)
        self.assertIn("preset-cookie-robot-shopee-creator", ids)

        for p in presets:
            validated = workflow_core.validate_workflow_steps(p["steps"])
            self.assertEqual(validated, p["steps"])

        presets[0]["steps"].append({"action": "wait", "seconds": 1})
        self.assertNotEqual(len(presets[0]["steps"]), len(warmup_presets.cookie_robot_presets()[0]["steps"]))

    def test_run_cookie_robot_batch_preset_locks_and_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pid1 = str(uuid.uuid4())
            pid2 = str(uuid.uuid4())
            profiles = [
                {"id": pid1, "name": "Prof 1", "fingerprint_seed": 23456, "locale": "vi-VN", "timezone": "Asia/Ho_Chi_Minh"},
                {"id": pid2, "name": "Prof 2", "fingerprint_seed": 34567},
            ]

            mock_page = MagicMock()
            mock_ctx = MagicMock()
            mock_ctx.pages = [mock_page]
            mock_ctx.cookies.return_value = [{"name": "c1"}, {"name": "c2"}]
            progress: list[dict] = []

            with (
                patch.object(core, "PROFILE_ROOT", root / "profiles"),
                patch.object(core, "DATA_ROOT", root),
                patch.object(duzk_engine, "launch_persistent_context", return_value=mock_ctx) as mock_launch,
                patch.object(
                    workflow_core,
                    "execute_playwright_workflow",
                    return_value={"ok": True, "completed": 3, "total": 3, "screenshots": []},
                ) as mock_exec,
            ):
                res = warmup_presets.run_cookie_robot_batch(
                    profiles,
                    preset_id="preset-cookie-robot-vn",
                    max_concurrent=2,
                    headless=True,
                    on_progress=progress.append,
                )

            self.assertEqual(res["total"], 2)
            self.assertEqual(res["ok"], 2)
            self.assertEqual(res["failed"], 0)
            self.assertEqual(res["skipped"], 0)
            self.assertEqual(res["preset_id"], "preset-cookie-robot-vn")
            self.assertEqual(mock_launch.call_count, 2)
            self.assertEqual(mock_exec.call_count, 2)
            self.assertEqual(mock_ctx.close.call_count, 2)
            self.assertEqual(len(progress), 2)
            # ProfileLock files must be released cleanly
            self.assertFalse((root / "profiles" / pid1 / ".manager.lock").exists())
            self.assertFalse((root / "profiles" / pid2 / ".manager.lock").exists())

    def test_run_cookie_robot_batch_skips_locked_and_supports_custom_urls_and_stop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pid_locked = str(uuid.uuid4())
            pid_open = str(uuid.uuid4())
            (root / "profiles" / pid_locked).mkdir(parents=True)

            mock_ctx = MagicMock()
            mock_ctx.pages = [MagicMock()]
            mock_ctx.cookies.return_value = []

            with (
                patch.object(core, "PROFILE_ROOT", root / "profiles"),
                patch.object(core, "DATA_ROOT", root),
                patch.object(duzk_engine, "launch_persistent_context", return_value=mock_ctx),
                patch.object(
                    workflow_core,
                    "execute_playwright_workflow",
                    return_value={"ok": True, "completed": 4, "total": 4},
                ) as mock_exec,
            ):
                # Hold OS ProfileLock on pid_locked
                held_lock = core.ProfileLock(root / "profiles" / pid_locked)
                held_lock.acquire()
                try:
                    res = warmup_presets.run_cookie_robot_batch(
                        [{"id": pid_locked, "name": "Locked"}, {"id": pid_open, "name": "Open"}],
                        custom_urls=["vnexpress.net", "https://tiki.vn"],
                        max_concurrent=1,
                        headless=True,
                    )
                finally:
                    held_lock.release()

            self.assertEqual(res["ok"], 1)
            self.assertEqual(res["skipped"], 1)
            self.assertEqual(res["preset_id"], "custom-cookie-robot")
            executed_steps = mock_exec.call_args[0][1]
            urls = [s["url"] for s in executed_steps if s["action"] == "goto"]
            self.assertEqual(urls, ["https://vnexpress.net", "https://tiki.vn"])

            # Unsafe custom URL rejected
            with self.assertRaises(ValueError):
                warmup_presets.run_cookie_robot_batch(
                    [{"id": pid_open, "name": "Open"}],
                    custom_urls=["file:///etc/passwd"],
                )

            # Pre-set stop_event skips execution
            stop_ev = threading.Event()
            stop_ev.set()
            stopped_res = warmup_presets.run_cookie_robot_batch(
                [{"id": pid_open, "name": "Open"}],
                stop_event=stop_ev,
            )
            self.assertTrue(stopped_res["stopped"])
            self.assertEqual(stopped_res["skipped"], 1)
            self.assertEqual(stopped_res["ok"], 0)


class TestAutomationScheduleStoreAndCron(unittest.TestCase):
    def test_cron_matcher_expressions_and_validation(self) -> None:
        self.assertTrue(sched_mod.cron_matches("30 9 * * 1-5", datetime(2026, 12, 25, 9, 30)))  # Friday
        self.assertFalse(sched_mod.cron_matches("30 9 * * 1-5", datetime(2026, 12, 26, 9, 30)))  # Saturday
        self.assertTrue(sched_mod.cron_matches("*/15 * * * *", datetime(2026, 12, 25, 14, 45)))
        self.assertFalse(sched_mod.cron_matches("*/15 * * * *", datetime(2026, 12, 25, 14, 44)))
        # Sunday both 0 and 7 and named sun/dec
        self.assertTrue(sched_mod.cron_matches("0 8 * dec 0", datetime(2026, 12, 27, 8, 0)))  # Sunday
        self.assertTrue(sched_mod.cron_matches("0 8 * dec 7", datetime(2026, 12, 27, 8, 0)))
        self.assertTrue(sched_mod.cron_matches("0 8 * dec sun", datetime(2026, 12, 27, 8, 0)))
        # Standard Vixie DOM+DOW OR semantics: 15th OR Monday
        self.assertTrue(sched_mod.cron_matches("0 12 15 * 1", datetime(2026, 12, 15, 12, 0)))  # Tuesday 15th
        self.assertTrue(sched_mod.cron_matches("0 12 15 * 1", datetime(2026, 12, 14, 12, 0)))  # Monday 14th
        self.assertFalse(sched_mod.cron_matches("0 12 15 * 1", datetime(2026, 12, 16, 12, 0)))  # Wed 16th
        # Macro
        self.assertTrue(sched_mod.cron_matches("@hourly", datetime(2026, 12, 25, 11, 0)))

        for bad in ("", "* * *", "65 * * * *", "0 25 * * *", "10-5 * * * *", "*/0 * * * *"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    sched_mod.validate_cron_expression(bad)

    def test_schedule_crud_and_all_four_trigger_types(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store_path = Path(tmp) / "automation_schedules.json"
            store = sched_mod.AutomationScheduleStore(store_path)

            s_daily = store.upsert(
                {
                    "name": "Daily Cookie",
                    "trigger_type": "daily",
                    "daily_time": "09:00",
                    "target_type": "cookie_robot",
                    "target_id": "preset-cookie-robot-vn",
                }
            )
            s_interval = store.upsert(
                {
                    "name": "Every 30m Analytics",
                    "trigger_type": "interval_minutes",
                    "interval_minutes": 30,
                    "target_type": "analytics_collect",
                    "params": {"platform": "TikTok"},
                }
            )
            s_weekdays = store.upsert(
                {
                    "name": "MWF Campaign",
                    "trigger_type": "weekdays",
                    "weekdays": ["mon", "wed", "fri"],
                    "daily_time": "14:00",
                    "target_type": "campaign",
                    "target_id": "camp-1",
                }
            )
            s_cron = store.upsert(
                {
                    "name": "Cron Workflow",
                    "trigger_type": "cron",
                    "cron": "15 10 * * 1-5",
                    "target_type": "workflow",
                    "target_id": "preset-ip-fingerprint",
                }
            )
            s_disabled = store.upsert(
                {
                    "name": "Disabled",
                    "enabled": False,
                    "trigger_type": "interval_minutes",
                    "interval_minutes": 1,
                    "target_type": "workflow",
                    "target_id": "preset-ip-fingerprint",
                }
            )

            # Reload from disk
            reloaded = sched_mod.AutomationScheduleStore(store_path)
            self.assertEqual(len(reloaded.list_schedules()), 5)
            self.assertEqual(len(reloaded.list_schedules(enabled_only=True)), 4)
            self.assertEqual(reloaded.get(s_cron["id"])["cron"], "15 10 * * 1-5")

            # 2026-12-25 is a Friday (weekday() == 4)
            # 08:30 -> only interval (never ran) is due
            due_0830 = {s["id"] for s in reloaded.evaluate_due(datetime(2026, 12, 25, 8, 30))}
            self.assertEqual(due_0830, {s_interval["id"]})
            reloaded.mark_ran(s_interval["id"], summary="ok 1", status="ok", now=datetime(2026, 12, 25, 8, 30))

            # 08:45 -> interval not yet elapsed (<30m), daily not yet 09:00
            self.assertEqual(reloaded.evaluate_due(datetime(2026, 12, 25, 8, 45)), [])

            # 09:00 -> daily due AND interval elapsed (30m)
            due_0900 = {s["id"] for s in reloaded.evaluate_due(datetime(2026, 12, 25, 9, 0))}
            self.assertEqual(due_0900, {s_daily["id"], s_interval["id"]})
            reloaded.mark_ran(s_daily["id"], summary="cookie ok", now=datetime(2026, 12, 25, 9, 1))
            reloaded.mark_ran(s_interval["id"], summary="kpi ok", now=datetime(2026, 12, 25, 9, 1))

            # 10:15 -> cron matches 15 10 * * 1-5 AND interval elapsed again; daily already ran today
            due_1015 = {s["id"] for s in reloaded.evaluate_due(datetime(2026, 12, 25, 10, 15))}
            self.assertEqual(due_1015, {s_cron["id"], s_interval["id"]})
            reloaded.mark_ran(s_cron["id"], summary="wf ok", now=datetime(2026, 12, 25, 10, 15, 5))

            # Same minute 10:15:45 -> cron must NOT fire twice in same minute
            due_1015_again = {s["id"] for s in reloaded.evaluate_due(datetime(2026, 12, 25, 10, 15, 45))}
            self.assertNotIn(s_cron["id"], due_1015_again)

            # 14:05 on Friday -> weekdays due (Mon/Wed/Fri)
            due_1405_fri = {s["id"] for s in reloaded.evaluate_due(datetime(2026, 12, 25, 14, 5))}
            self.assertIn(s_weekdays["id"], due_1405_fri)

            # Saturday 14:05 -> weekdays NOT due, daily IS due (new day)
            due_sat = {s["id"] for s in reloaded.evaluate_due(datetime(2026, 12, 26, 14, 5))}
            self.assertNotIn(s_weekdays["id"], due_sat)
            self.assertIn(s_daily["id"], due_sat)

            # Mark ran tracking & removal
            updated = reloaded.get(s_daily["id"])
            self.assertEqual(updated["run_count"], 1)
            self.assertEqual(updated["last_summary"], "cookie ok")
            self.assertNotIn(s_disabled["id"], due_sat)

            self.assertTrue(reloaded.remove(s_disabled["id"]))
            self.assertFalse(reloaded.remove(s_disabled["id"]))
            self.assertIsNone(reloaded.get(s_disabled["id"]))


class TestRunScheduledTargetDispatcher(unittest.TestCase):
    def test_dispatches_all_four_target_types_and_scheduler_loop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pstore = core.ProfileStore(root / "profiles.json")
            p1 = pstore.upsert({"name": "Acc 1", "platform": "Facebook", "account_status": "Live"})
            p2 = pstore.upsert({"name": "Acc 2", "platform": "TikTok", "account_status": "Live"})
            pxstore = core.ProxyStore(root / "proxies.json")

            wf_store = workflow_core.WorkflowStore(root / "workflows.json")
            wf = wf_store.create("Check Home", [{"action": "goto", "url": "https://example.com"}])

            cstore = creator_ops.CampaignStore(root / "campaigns.json")
            camp = cstore.upsert(
                {
                    "name": "Seed Campaign",
                    "platform": "Facebook",
                    "profile_ids": [p1["id"]],
                    "target_urls": ["https://fb.com/post/10"],
                    "caption_template": "Nice post",
                    "delay_min_sec": 0,
                    "delay_max_sec": 0,
                }
            )
            ledger = creator_ops.CampaignLedger(root / "campaign_history.jsonl")

            # 1. workflow (per-profile callback signature)
            wf_calls: list[str] = []

            def fake_wf_runner(profile, steps):
                wf_calls.append(profile["id"])
                return {"ok": True, "steps": len(steps)}

            wf_res = creator_ops.run_scheduled_target(
                {"id": "s-wf", "name": "WF", "target_type": "workflow", "target_id": wf["id"], "profile_ids": [p1["id"]]},
                store=pstore,
                proxy_store=pxstore,
                workflow_store=wf_store,
                workflow_runner_fn=fake_wf_runner,
            )
            self.assertTrue(wf_res["ok"])
            self.assertEqual(wf_calls, [p1["id"]])

            # 1b. workflow default execution path (workflow_runner_fn=None)
            mock_ctx = MagicMock()
            mock_ctx.pages = [MagicMock()]
            with (
                patch.object(core, "PROFILE_ROOT", root / "profiles"),
                patch.object(duzk_engine, "launch_persistent_context", return_value=mock_ctx) as mock_wf_launch,
                patch.object(
                    workflow_core,
                    "execute_playwright_workflow",
                    return_value={"ok": True, "completed": 1, "total": 1},
                ) as mock_wf_exec,
            ):
                wf_def_res = creator_ops.run_scheduled_target(
                    {
                        "id": "s-wf-def",
                        "name": "WF Default",
                        "target_type": "workflow",
                        "target_id": wf["id"],
                        "profile_ids": [p1["id"]],
                    },
                    store=pstore,
                    proxy_store=pxstore,
                    workflow_store=wf_store,
                )
            self.assertTrue(wf_def_res["ok"])
            self.assertEqual(mock_wf_launch.call_count, 1)
            self.assertEqual(mock_wf_exec.call_count, 1)
            self.assertEqual(mock_ctx.close.call_count, 1)
            self.assertFalse((root / "profiles" / p1["id"] / ".manager.lock").exists())

            # 2. campaign
            camp_res = creator_ops.run_scheduled_target(
                {"id": "s-camp", "name": "Camp", "target_type": "campaign", "target_id": camp["id"]},
                store=pstore,
                proxy_store=pxstore,
                ledger=ledger,
                campaign_store=cstore,
                runner_fn=lambda task: {"ok": True, "url": task["target_url"]},
            )
            self.assertTrue(camp_res["ok"])
            self.assertEqual(camp_res["result"]["ok_count"], 1)
            self.assertTrue(ledger.has_completed(p1["id"], "https://fb.com/post/10"))

            # 3. cookie_robot
            cr_mock = MagicMock(return_value={"ok": 2, "failed": 0, "skipped": 0, "total": 2, "stopped": False, "results": []})
            cr_res = creator_ops.run_scheduled_target(
                {"id": "s-cr", "name": "CR", "target_type": "cookie_robot", "target_id": "preset-cookie-robot-vn"},
                store=pstore,
                proxy_store=pxstore,
                cookie_robot_fn=cr_mock,
            )
            self.assertTrue(cr_res["ok"])
            cr_mock.assert_called_once()
            self.assertEqual(len(cr_mock.call_args[0][0]), 2)

            # 4. analytics_collect (both custom callback & default CDP path)
            ana_mock = MagicMock(return_value={"ok": True, "collected": 2})
            ana_res = creator_ops.run_scheduled_target(
                {"id": "s-ana", "name": "Ana", "target_type": "analytics_collect", "params": {"platform": "TikTok"}},
                store=pstore,
                proxy_store=pxstore,
                analytics_fn=ana_mock,
            )
            self.assertTrue(ana_res["ok"])
            ana_mock.assert_called_once()

            metrics_path = root / "channel_metrics.json"
            with patch.object(
                analytics_core,
                "collect_channel_metrics_via_cdp",
                return_value={
                    "ok": True,
                    "profile_id": p2["id"],
                    "profile_name": p2["name"],
                    "platform": "TikTok",
                    "url": "https://www.tiktok.com/tiktokstudio",
                    "followers": 500,
                    "views": 12000,
                    "likes": 800,
                    "videos": 12,
                    "health_status": "Live",
                    "raw_metrics": {},
                    "timestamp": "2026-12-25T10:00:00",
                },
            ):
                ana_cdp_res = creator_ops.run_scheduled_target(
                    {
                        "id": "s-ana2",
                        "name": "AnaCDP",
                        "target_type": "analytics_collect",
                        "profile_ids": [p2["id"]],
                        "params": {"platform": "TikTok", "debug_ports": {p2["id"]: 9222}, "metrics_path": str(metrics_path)},
                    },
                    store=pstore,
                    proxy_store=pxstore,
                )
            self.assertTrue(ana_cdp_res["ok"])
            mstore = analytics_core.ChannelMetricsStore(metrics_path)
            self.assertEqual(len(mstore.list_snapshots(profile_id=p2["id"])), 1)

            # Error handling
            missing_res = creator_ops.run_scheduled_target(
                {"id": "s-miss", "target_type": "campaign", "target_id": "nonexistent"},
                store=pstore,
                proxy_store=pxstore,
                campaign_store=cstore,
            )
            self.assertFalse(missing_res["ok"])

            with self.assertRaises(ValueError):
                creator_ops.run_scheduled_target(
                    {"id": "s-bad", "target_type": "unknown_target"},
                    store=pstore,
                    proxy_store=pxstore,
                )

            # Full AutomationScheduleStore -> evaluate_due -> run_scheduled_target -> mark_ran flow
            sched_store = sched_mod.AutomationScheduleStore(root / "schedules.json")
            item = sched_store.upsert(
                {
                    "name": "E2E Cookie",
                    "trigger_type": "interval_minutes",
                    "interval_minutes": 60,
                    "target_type": "cookie_robot",
                    "target_id": "preset-cookie-robot-global",
                }
            )
            due = sched_store.evaluate_due(datetime(2026, 12, 25, 11, 0))
            self.assertEqual(len(due), 1)
            dispatch_res = creator_ops.run_scheduled_target(
                due[0],
                store=pstore,
                proxy_store=pxstore,
                cookie_robot_fn=cr_mock,
            )
            sched_store.mark_ran(
                due[0]["id"],
                summary=dispatch_res["summary"],
                status="ok" if dispatch_res["ok"] else "failed",
                now=datetime(2026, 12, 25, 11, 0),
            )
            self.assertEqual(sched_store.evaluate_due(datetime(2026, 12, 25, 11, 15)), [])
            self.assertEqual(sched_store.get(item["id"])["run_count"], 1)


if __name__ == "__main__":
    unittest.main()
