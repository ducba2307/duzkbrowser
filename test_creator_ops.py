"""Unit tests for creator_ops.py and the 6 new Creator-Ops MCP tools."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import random
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

import cloak_mcp_server as mcp
import creator_ops as ops
import manager_core as core


class TestCheckpointDetector(unittest.TestCase):
    def test_detects_live_checkpoint_die_restricted_and_logged_out(self) -> None:
        live = ops.detect_account_health_from_page("https://www.facebook.com/", "Facebook", "News Feed")
        self.assertEqual(live["status"], "Live")

        cp = ops.detect_account_health_from_page("https://www.facebook.com/checkpoint/?next", "Confirm your identity", "")
        self.assertEqual(cp["status"], "Checkpoint")
        self.assertEqual(cp["suggested_account_status"], "Checkpoint")

        die = ops.detect_account_health_from_page("https://www.facebook.com/", "Notice", "We suspended your account")
        self.assertEqual(die["status"], "Die")

        restr = ops.detect_account_health_from_page("https://www.facebook.com/", "FB", "Tài khoản bị hạn chế quảng cáo")
        self.assertEqual(restr["status"], "Hạn chế")

        lo = ops.detect_account_health_from_page("https://accounts.google.com/v3/signin", "Sign in", "")
        self.assertEqual(lo["status"], "Chưa đăng nhập")
        self.assertEqual(lo["suggested_account_status"], "Checkpoint")


class TestPlatformAutoSyncAndScheduler(unittest.TestCase):
    def test_sync_platforms_updates_khac_and_adds_tags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = core.ProfileStore(Path(tmp) / "profiles.json")
            p1 = store.upsert(
                {
                    "name": "Profile 01",
                    "platform": "Khác",
                    "tags": ["VIP"],
                    "detected_accounts": {
                        "facebook": {"logged_in": True, "uid": "10001"},
                        "tiktok": {"logged_in": True, "identifier": "@shop99"},
                    },
                }
            )
            res = ops.sync_platforms_from_detected_accounts(store)
            self.assertEqual(res["updated"], 1)
            reloaded = store.get(p1["id"])
            self.assertEqual(reloaded["platform"], "Facebook")
            self.assertIn("VIP", reloaded["tags"])
            self.assertIn("Facebook", reloaded["tags"])
            self.assertIn("TikTok", reloaded["tags"])

    def test_warmup_schedule_and_logs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sched = ops.WarmupScheduleStore(Path(tmp) / "warmup_schedule.json")
            self.assertFalse(sched.is_due())
            saved = sched.save({"enabled": True, "daily_time": "08:30", "max_profiles_per_run": 5})
            self.assertEqual(saved["daily_time"], "08:30")
            self.assertFalse(sched.is_due(datetime(2026, 12, 19, 8, 0)))
            self.assertTrue(sched.is_due(datetime(2026, 12, 19, 9, 0)))
            sched.mark_ran("OK 5/5", now=datetime(2026, 12, 19, 9, 5))
            self.assertFalse(sched.is_due(datetime(2026, 12, 19, 10, 0)))

            logs = ops.WarmupLogStore(Path(tmp) / "warmup_logs.jsonl")
            logs.append(profile_id="p1", profile_name="P1", platform="Facebook", preset_name="FB", status="ok", health_status="Live", timestamp="2026-12-19T09:01:00")
            logs.append(profile_id="p2", profile_name="P2", platform="TikTok", preset_name="TT", status="ok", health_status="Checkpoint", timestamp="2026-12-19T09:02:00")
            summary = logs.daily_summary("2026-12-19")
            self.assertEqual(summary["total_runs"], 2)
            self.assertEqual(summary["checkpoints"], 1)


class TestPublisherCampaignsAndMcpTools(unittest.TestCase):
    def test_build_publish_package_and_campaign_antiduplicate_and_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            media = root / "clip.mp4"
            media.write_bytes(b"mp4")

            pkg = ops.build_publish_package(
                {"id": "p1", "name": "Profile 01"},
                platform="TikTok Studio",
                caption_template="{Deal hot|Săn sale} ngay hôm nay!",
                affiliate_base_url="https://shope.ee/abc",
                hashtags="#aff #tiktok",
                media_paths=[str(media)],
                rng=random.Random(1),
            )
            self.assertTrue(pkg["ok"])
            self.assertIn("sub_id=profile-01", pkg["tracked_url"])
            self.assertIn("#aff #tiktok", pkg["caption"])
            self.assertEqual(len(pkg["media_paths"]), 1)

            cstore = ops.CampaignStore(root / "campaigns.json")
            ledger = ops.CampaignLedger(root / "campaign_history.jsonl")
            camp = cstore.upsert(
                {
                    "name": "Seeding T12",
                    "platform": "Facebook",
                    "target_urls": "https://fb.com/post/1\nhttps://fb.com/post/2",
                    "caption_template": "{Hay quá|Đỉnh thật}",
                    "affiliate_base_url": "https://shope.ee/xyz",
                }
            )
            profiles = [
                {"id": "p1", "name": "Nick 1", "account_status": "Live"},
                {"id": "p2", "name": "Nick 2", "account_status": "Checkpoint"},
            ]
            plan1 = ledger.plan_tasks(camp, profiles, rng=random.Random(2))
            self.assertEqual(plan1["planned_count"], 2)
            self.assertEqual(plan1["skipped_duplicates"], 0)

            # Record first task -> next plan must skip it
            t0 = plan1["tasks"][0]
            ledger.record_action(**t0, status="ok")
            plan2 = ledger.plan_tasks(camp, profiles, rng=random.Random(2))
            self.assertEqual(plan2["planned_count"], 1)
            self.assertEqual(plan2["skipped_duplicates"], 1)

            csv_res = ledger.export_report(root / "report.csv", campaign_id=camp["id"])
            xlsx_res = ledger.export_report(root / "report.xlsx", campaign_id=camp["id"])
            self.assertEqual(csv_res["rows"], 1)
            self.assertEqual(xlsx_res["rows"], 1)
            self.assertTrue((root / "report.csv").is_file())
            self.assertTrue((root / "report.xlsx").is_file())

    def test_new_creator_ops_mcp_tools(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "profiles.json"
            px_path = root / "proxies.json"
            mock_cdp = MagicMock(spec=mcp.CdpPageController)
            mock_cdp.snapshot.return_value = {"ok": True, "url": "https://www.facebook.com/checkpoint", "title": "Checkpoint", "visible_text": "Confirm your identity"}
            backend = mcp.HybridBackend(
                api_config_loader=lambda: {"port": 59998, "token": "none"},
                profile_store_factory=lambda: core.ProfileStore(cfg_path),
                proxy_store_factory=lambda: core.ProxyStore(px_path),
                cdp=mock_cdp,
                data_root=root,
            )
            p = backend.create_profile(
                {
                    "name": "Creator A",
                    "platform": "Khác",
                    "detected_accounts": {"tiktok": {"logged_in": True, "identifier": "@creator_a"}},
                }
            )["profile"]
            srv = mcp.McpStdioServer(backend=backend)
            tool_names = {t["name"] for t in srv._tools}
            for expected in (
                "sync_profile_platforms",
                "check_account_health",
                "warmup_schedule",
                "prepare_social_post",
                "manage_campaigns",
                "export_campaign_report",
            ):
                self.assertIn(expected, tool_names)

            sync_res = srv._call_tool("sync_profile_platforms", {})
            self.assertFalse(sync_res["isError"])
            self.assertEqual(backend.get_profile_detail(p["id"])["profile"]["platform"], "TikTok")

            post_res = srv._call_tool(
                "prepare_social_post",
                {
                    "profile": p["id"],
                    "platform": "TikTok Studio",
                    "caption_template": "Test {1|2}",
                    "affiliate_base_url": "https://shope.ee/deal",
                    "open_in_browser": False,
                },
            )
            self.assertFalse(post_res["isError"])
            self.assertIn("sub_id=creator-a", post_res["content"][0]["text"])


class TestCampaignRunner(unittest.TestCase):
    def test_comment_input_selectors_cover_core_platforms(self) -> None:
        for plat in ("Facebook", "TikTok", "YouTube"):
            self.assertIn(plat, ops.COMMENT_INPUT_SELECTORS)
            sels = ops.COMMENT_INPUT_SELECTORS[plat]
            self.assertIsInstance(sels, list)
            self.assertGreater(len(sels), 0)
            for s in sels:
                self.assertIsInstance(s, str)
                self.assertTrue(s.strip())

    def test_run_campaign_tasks_dedup_jitter_outcomes_and_ledger_recording(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = ops.CampaignLedger(root / "campaign_history.jsonl")
            campaign = {
                "id": "camp-1",
                "name": "Seeding Flash Sale",
                "platform": "Facebook",
                "target_urls": [
                    "https://fb.com/post/1",
                    "https://fb.com/post/2",
                    "https://fb.com/post/3",
                ],
                "caption_template": "{Hay quá|Chốt đơn}",
                "affiliate_base_url": "https://shope.ee/deal",
                "delay_min_sec": 3,
                "delay_max_sec": 7,
            }
            profiles = [
                {"id": "p1", "name": "Nick 1", "account_status": "Live"},
                {"id": "p2", "name": "Nick 2", "account_status": "Die"},
            ]
            # Pre-record post/1 as already completed -> must be deduplicated
            ledger.record_action(
                campaign_id="camp-1",
                campaign_name="Seeding Flash Sale",
                profile_id="p1",
                profile_name="Nick 1",
                platform="Facebook",
                target_url="https://fb.com/post/1",
                rendered_text="old",
                status="ok",
            )

            sleeps: list[float] = []
            progress_events: list[dict] = []

            def fake_runner(task: dict) -> dict:
                if task["target_url"].endswith("/2"):
                    return {"ok": True, "comment_filled": True}
                return {"ok": False, "error": "Account Checkpoint: locked"}

            res = ops.run_campaign_tasks(
                campaign,
                profiles,
                ledger=ledger,
                runner_fn=fake_runner,
                max_concurrent=1,
                on_progress=progress_events.append,
                sleep_fn=sleeps.append,
                rng=random.Random(42),
            )

            self.assertTrue(res["ok"])
            self.assertEqual(res["campaign_id"], "camp-1")
            self.assertEqual(res["total"], 2)
            self.assertEqual(res["skipped_duplicates"], 1)
            self.assertEqual(res["ok_count"], 1)
            self.assertEqual(res["failed_count"], 1)
            self.assertEqual(res["skipped_count"], 0)
            self.assertEqual(len(res["results"]), 2)

            # Jitter delay called once between the 2 executed tasks, within [3, 7]
            self.assertEqual(len(sleeps), 1)
            self.assertGreaterEqual(sleeps[0], 3.0)
            self.assertLessEqual(sleeps[0], 7.0)

            # Progress callback called after each task
            self.assertEqual(len(progress_events), 2)
            self.assertEqual(progress_events[-1]["completed"], 2)
            self.assertEqual(progress_events[-1]["total"], 2)
            self.assertEqual(progress_events[-1]["ok"], 1)
            self.assertEqual(progress_events[-1]["failed"], 1)
            self.assertEqual(progress_events[-1]["skipped"], 0)

            # Ledger recorded both new actions (1 pre-existing + 2 new = 3 total)
            recs = ledger.list_records(campaign_id="camp-1")
            self.assertEqual(len(recs), 3)
            by_url = {r["target_url"]: r for r in recs}
            self.assertEqual(by_url["https://fb.com/post/2"]["status"], "ok")
            self.assertEqual(by_url["https://fb.com/post/3"]["status"], "failed")
            self.assertIn("Checkpoint", by_url["https://fb.com/post/3"]["error"])

            # Re-running campaign skips post/1 and post/2 (both ok), retries only post/3
            res2 = ops.run_campaign_tasks(
                campaign,
                profiles,
                ledger=ledger,
                runner_fn=lambda t: {"ok": True},
                max_concurrent=1,
                sleep_fn=lambda _: None,
                rng=random.Random(42),
            )
            self.assertEqual(res2["total"], 1)
            self.assertEqual(res2["skipped_duplicates"], 2)
            self.assertEqual(res2["ok_count"], 1)

    def test_run_campaign_tasks_bounded_concurrency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ledger = ops.CampaignLedger(Path(tmp) / "history.jsonl")
            campaign = {
                "id": "camp-conc",
                "name": "Concurrency Test",
                "platform": "TikTok",
                "target_urls": [f"https://tiktok.com/@u/video/{i}" for i in range(6)],
                "caption_template": "Nice",
                "delay_min_sec": 0,
                "delay_max_sec": 0,
            }
            profiles = [{"id": "p1", "name": "Nick 1", "account_status": "Live"}]

            lock = threading.Lock()
            active = 0
            peak = 0

            def slow_runner(_task: dict) -> dict:
                nonlocal active, peak
                with lock:
                    active += 1
                    peak = max(peak, active)
                time.sleep(0.05)
                with lock:
                    active -= 1
                return {"ok": True}

            res = ops.run_campaign_tasks(
                campaign,
                profiles,
                ledger=ledger,
                runner_fn=slow_runner,
                max_concurrent=2,
            )
            self.assertEqual(res["ok_count"], 6)
            self.assertLessEqual(peak, 2)
            self.assertGreaterEqual(peak, 1)

    def test_run_campaign_tasks_stop_event_skips_and_does_not_record_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ledger = ops.CampaignLedger(Path(tmp) / "history.jsonl")
            campaign = {
                "id": "camp-stop",
                "name": "Stop Test",
                "platform": "YouTube",
                "target_urls": [
                    "https://youtube.com/watch?v=1",
                    "https://youtube.com/watch?v=2",
                    "https://youtube.com/watch?v=3",
                ],
                "caption_template": "Great video",
                "delay_min_sec": 0,
                "delay_max_sec": 0,
            }
            profiles = [{"id": "p1", "name": "Nick 1", "account_status": "Live"}]
            stop_ev = threading.Event()
            executed_urls: list[str] = []

            def runner(task: dict) -> dict:
                executed_urls.append(task["target_url"])
                stop_ev.set()
                return {"ok": True}

            res = ops.run_campaign_tasks(
                campaign,
                profiles,
                ledger=ledger,
                runner_fn=runner,
                max_concurrent=1,
                stop_event=stop_ev,
            )
            self.assertEqual(res["total"], 3)
            self.assertEqual(res["ok_count"], 1)
            self.assertEqual(res["skipped_count"], 2)
            self.assertEqual(res["failed_count"], 0)
            self.assertEqual(len(executed_urls), 1)
            # Only the 1 executed task should be recorded in the ledger
            recs = ledger.list_records(campaign_id="camp-stop")
            self.assertEqual(len(recs), 1)

    def test_execute_seeding_task_cdp_checkpoint_and_live_submit(self) -> None:
        mock_page = MagicMock()
        mock_page.url = "https://www.facebook.com/checkpoint"
        mock_page.title.return_value = "Checkpoint"
        mock_page.evaluate.return_value = "Confirm your identity"

        mock_ctx = MagicMock()
        mock_ctx.new_page.return_value = mock_page
        mock_browser = MagicMock()
        mock_browser.contexts = [mock_ctx]
        mock_pw = MagicMock()
        mock_pw.chromium.connect_over_cdp.return_value = mock_browser
        mock_pw_cm = MagicMock()
        mock_pw_cm.__enter__.return_value = mock_pw

        task = {
            "platform": "Facebook",
            "target_url": "https://www.facebook.com/post/123",
            "rendered_text": "Sản phẩm quá đỉnh!",
        }

        with patch("playwright.sync_api.sync_playwright", return_value=mock_pw_cm):
            cp_res = ops.execute_seeding_task_cdp(task=task, debug_port=9222, auto_submit=True)
            self.assertFalse(cp_res["ok"])
            self.assertEqual(cp_res["health"]["status"], "Checkpoint")
            self.assertIn("Account Checkpoint", cp_res["error"])
            mock_page.keyboard.insert_text.assert_not_called()

            # Now simulate Live page with visible comment box
            mock_page.url = "https://www.facebook.com/post/123"
            mock_page.title.return_value = "Facebook Post"
            mock_page.evaluate.return_value = "News Feed"
            mock_loc = MagicMock()
            mock_loc.count.return_value = 1
            mock_loc.is_visible.return_value = True
            mock_page.locator.return_value.first = mock_loc

            live_res = ops.execute_seeding_task_cdp(task=task, debug_port=9222, auto_submit=True)
            self.assertTrue(live_res["ok"])
            self.assertTrue(live_res["comment_filled"])
            self.assertTrue(live_res["submitted"])
            self.assertEqual(live_res["health"]["status"], "Live")
            mock_page.keyboard.insert_text.assert_called_once_with("Sản phẩm quá đỉnh!")
            mock_page.keyboard.press.assert_called_once_with("Enter")


if __name__ == "__main__":
    unittest.main()
