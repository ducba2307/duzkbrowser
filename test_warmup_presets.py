from __future__ import annotations

import threading
import time
import unittest
from unittest.mock import MagicMock, patch

import manager_core
import workflow_core
from warmup_presets import (
    CREATOR_BOOKMARKS,
    SOCIAL_TEMPLATES,
    build_warmup_queue,
    pick_preset_for_profile,
    run_warmup_queue,
    social_warmup_presets,
)


class TestSocialTemplatesAndBookmarks(unittest.TestCase):
    def test_social_templates_match_builtin_schema(self) -> None:
        self.assertEqual(len(SOCIAL_TEMPLATES), 4)
        required_keys = {"id", "name", "platform", "home_url", "group", "tags"}
        existing_ids = {item["id"] for item in manager_core.BUILTIN_TEMPLATES}

        by_name = {item["name"]: item for item in SOCIAL_TEMPLATES}
        self.assertIn("YouTube / Shorts Studio", by_name)
        self.assertIn("TikTok Studio & Shop", by_name)
        self.assertIn("Facebook Business & Reels", by_name)
        self.assertIn("Shopee Affiliate Hub", by_name)

        self.assertEqual(by_name["YouTube / Shorts Studio"]["platform"], "YouTube")
        self.assertEqual(by_name["YouTube / Shorts Studio"]["home_url"], "https://studio.youtube.com")
        self.assertEqual(by_name["YouTube / Shorts Studio"]["group"], "YouTube")
        self.assertEqual(by_name["YouTube / Shorts Studio"]["tags"], ["youtube", "content"])

        self.assertEqual(by_name["TikTok Studio & Shop"]["platform"], "TikTok")
        self.assertEqual(by_name["TikTok Studio & Shop"]["home_url"], "https://www.tiktok.com/tiktokstudio")
        self.assertEqual(by_name["TikTok Studio & Shop"]["group"], "TikTok")
        self.assertEqual(by_name["TikTok Studio & Shop"]["tags"], ["tiktok", "affiliate"])

        self.assertEqual(by_name["Facebook Business & Reels"]["platform"], "Facebook")
        self.assertEqual(by_name["Facebook Business & Reels"]["home_url"], "https://business.facebook.com")
        self.assertEqual(by_name["Facebook Business & Reels"]["group"], "Facebook")
        self.assertEqual(by_name["Facebook Business & Reels"]["tags"], ["facebook", "reels"])

        self.assertEqual(by_name["Shopee Affiliate Hub"]["platform"], "Shopee")
        self.assertEqual(by_name["Shopee Affiliate Hub"]["home_url"], "https://affiliate.shopee.vn")
        self.assertEqual(by_name["Shopee Affiliate Hub"]["group"], "Affiliate")
        self.assertEqual(by_name["Shopee Affiliate Hub"]["tags"], ["affiliate", "shopee"])

        for tpl in SOCIAL_TEMPLATES:
            self.assertTrue(required_keys.issubset(tpl.keys()))
            self.assertIn(tpl["id"], existing_ids)
            self.assertTrue(tpl["home_url"].startswith("https://"))
            self.assertIsInstance(tpl["tags"], list)

        # Verify BUILTIN_TEMPLATES has no duplicate IDs after merging SOCIAL_TEMPLATES
        merged_ids = [item["id"] for item in manager_core.BUILTIN_TEMPLATES]
        self.assertEqual(len(merged_ids), len(set(merged_ids)))

    def test_creator_bookmarks(self) -> None:
        expected_names = [
            "YouTube Studio",
            "TikTok Studio",
            "TikTok Shop Seller VN",
            "Facebook Business Suite",
            "Facebook Ads Manager",
            "Shopee Affiliate",
            "Canva",
            "CapCut Web",
        ]
        names = [item["name"] for item in CREATOR_BOOKMARKS]
        for expected in expected_names:
            self.assertIn(expected, names)
        for item in CREATOR_BOOKMARKS:
            self.assertEqual(set(item.keys()), {"name", "url"})
            self.assertTrue(item["name"].strip())
            self.assertTrue(item["url"].startswith("https://"))

        builtin_urls = [
            str(item.get("url") or "").rstrip("/").lower()
            for item in manager_core.BUILTIN_DEFAULT_BOOKMARKS
        ]
        self.assertEqual(len(builtin_urls), len(set(builtin_urls)))
        for item in CREATOR_BOOKMARKS:
            self.assertIn(item["url"].rstrip("/").lower(), builtin_urls)

    def test_profile_clone_excludes_account_credentials(self) -> None:
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            store = manager_core.ProfileStore(Path(tmp) / "profiles.json")
            src = store.upsert(
                {
                    "name": "Creator 1",
                    "platform": "TikTok",
                    "account_username": "creator_1",
                    "account_email": "c1@example.com",
                    "account_password": "secret",
                    "account_2fa_secret": "JBSWY3DPEHPK3PXP",
                    "account_recovery_email": "rec@example.com",
                    "account_status": "Live",
                    "channel_url": "https://tiktok.com/@creator_1",
                    "last_warmed_at": "2026-11-30T09:00:00",
                }
            )
            cloned = store.clone_config(src["id"])
            for excluded_key in (
                "account_username",
                "account_email",
                "account_password",
                "account_2fa_secret",
                "account_recovery_email",
                "last_warmed_at",
            ):
                self.assertEqual(cloned[excluded_key], "")


class TestSocialWarmupPresets(unittest.TestCase):
    def test_all_presets_present_and_validate_with_workflow_core(self) -> None:
        presets = social_warmup_presets()
        self.assertEqual(len(presets), 12)

        by_name = {p["name"]: p for p in presets}
        expected = {
            "Facebook Warm-up Tự nhiên": "Facebook",
            "Facebook Nick mới (An toàn 1-3 ngày)": "Facebook",
            "Facebook Business & Reels Check": "Facebook",
            "TikTok Warm-up For You": "TikTok",
            "TikTok Explore (Nuôi tệp đề xuất)": "TikTok",
            "TikTok Studio Check": "TikTok",
            "YouTube Warm-up & Shorts": "YouTube",
            "YouTube Studio Check": "YouTube",
            "Google Trust & Tin tức VN": "Google",
            "Nuôi Cookie Đa nền tảng (Profile Chung)": "Khác",
            "Shopee Affiliate & Check IP": "Shopee",
            "Instagram & Threads Warm-up": "Facebook",
        }
        self.assertEqual(set(by_name.keys()), set(expected.keys()))

        ids = [p["id"] for p in presets]
        self.assertEqual(len(ids), len(set(ids)))

        allowed_actions = {
            "goto",
            "wait",
            "scroll",
            "press",
            "screenshot",
            "loop",
            "random_wait",
            "random_scroll",
            "random_goto",
        }
        for name, expected_platform in expected.items():
            preset = by_name[name]
            self.assertEqual(preset["platform"], expected_platform)
            self.assertTrue(preset["description"])
            self.assertIsInstance(preset["steps"], list)
            self.assertGreater(len(preset["steps"]), 0)

            validated = workflow_core.validate_workflow_steps(preset["steps"])
            self.assertEqual(validated, preset["steps"])

            for step in preset["steps"]:
                self.assertIn(step["action"], allowed_actions)
                if step["action"] == "loop":
                    for sub in step["steps"]:
                        self.assertIn(sub["action"], allowed_actions)

        self.assertEqual(pick_preset_for_profile({"platform": "Facebook"})["id"], "preset-social-facebook-warmup")
        self.assertEqual(pick_preset_for_profile({"platform": "TikTok"})["id"], "preset-social-tiktok-warmup")
        self.assertEqual(pick_preset_for_profile({"platform": "YouTube"})["id"], "preset-social-youtube-warmup")
        self.assertEqual(pick_preset_for_profile({"platform": "Google"})["id"], "preset-social-google-news-trust")
        self.assertEqual(pick_preset_for_profile({"platform": "Khác"})["id"], "preset-social-multi-cookie-warmup")

    def test_loop_arrow_down_and_studio_screenshots(self) -> None:
        by_name = {p["name"]: p for p in social_warmup_presets()}

        for key in ("TikTok Warm-up For You", "YouTube Warm-up & Shorts"):
            loop_steps = [s for s in by_name[key]["steps"] if s["action"] == "loop"]
            self.assertTrue(loop_steps)
            self.assertTrue(
                any(
                    sub.get("action") == "press" and sub.get("key") == "ArrowDown"
                    for lp in loop_steps
                    for sub in lp["steps"]
                )
            )

        for key in ("TikTok Studio Check", "YouTube Studio Check"):
            actions = [s["action"] for s in by_name[key]["steps"]]
            self.assertIn("goto", actions)
            self.assertIn("screenshot", actions)

    def test_presets_return_independent_copies(self) -> None:
        first = social_warmup_presets()
        first[0]["steps"].append({"action": "wait", "seconds": 1})
        second = social_warmup_presets()
        self.assertNotEqual(len(first[0]["steps"]), len(second[0]["steps"]))

    def test_presets_execute_cleanly_in_workflow_core(self) -> None:
        mock_page = MagicMock()
        mock_page.mouse = MagicMock()
        mock_page.keyboard = MagicMock()
        with patch("workflow_core.time.sleep", return_value=None):
            for preset in social_warmup_presets():
                with self.subTest(preset=preset["id"]):
                    res = workflow_core.execute_playwright_workflow(
                        mock_page,
                        preset["steps"],
                        screenshot_dir=".",
                    )
                    self.assertTrue(res["ok"])
                    self.assertEqual(res["completed"], len(preset["steps"]))


class TestBuildWarmupQueue(unittest.TestCase):
    def setUp(self) -> None:
        self.profiles = [
            {
                "id": "p1",
                "name": "FB Newest",
                "platform": "Facebook",
                "account_status": "Live",
                "last_warmed_at": "2026-11-29T12:00:00",
            },
            {
                "id": "p2",
                "name": "FB Never",
                "platform": "Facebook",
                "account_status": "Đang nuôi",
                "last_warmed_at": "",
            },
            {
                "id": "p3",
                "name": "TT Oldest",
                "platform": "TikTok",
                "account_status": "Live",
                "last_warmed_at": "2026-11-20T08:00:00Z",
            },
            {
                "id": "p4",
                "name": "FB Checkpoint",
                "platform": "Facebook",
                "account_status": "Checkpoint",
                "last_warmed_at": "",
            },
            {
                "id": "p5",
                "name": "YT Die",
                "platform": "YouTube",
                "account_status": "Die",
                "last_warmed_at": "",
            },
            {
                "id": "p6",
                "name": "YT Never",
                "platform": "YouTube",
                "account_status": "",
                # missing last_warmed_at key completely
            },
            {
                "id": "p7",
                "name": "TT Mid",
                "platform": "TikTok",
                "account_status": "Hạn chế",
                "last_warmed_at": "2026-11-25T10:00:00+07:00",
            },
        ]

    def test_sorts_never_warmed_then_oldest_and_excludes_bad_statuses(self) -> None:
        queue = build_warmup_queue(self.profiles)
        ids = [p["id"] for p in queue]
        # p4 (Checkpoint) and p5 (Die) excluded.
        # Never warmed (p2, p6) first in original relative order, then p3 (Nov 20), p7 (Nov 25), p1 (Nov 29)
        self.assertEqual(ids, ["p2", "p6", "p3", "p7", "p1"])

    def test_platform_and_status_filters_case_insensitive(self) -> None:
        fb_queue = build_warmup_queue(self.profiles, platform_filter="facebook")
        self.assertEqual([p["id"] for p in fb_queue], ["p2", "p1"])

        live_queue = build_warmup_queue(self.profiles, status_filter="live")
        self.assertEqual([p["id"] for p in live_queue], ["p3", "p1"])

        # Custom exclude_statuses=() allows inspecting Checkpoint/Die
        checkpoint_queue = build_warmup_queue(
            self.profiles,
            status_filter="Checkpoint",
            exclude_statuses=(),
        )
        self.assertEqual([p["id"] for p in checkpoint_queue], ["p4"])

    def test_unparseable_timestamp_placed_after_valid_timestamps(self) -> None:
        items = [
            {"id": "bad", "last_warmed_at": "not-a-date", "account_status": "Live"},
            {"id": "valid", "last_warmed_at": "2026-11-28T00:00:00", "account_status": "Live"},
            {"id": "never", "last_warmed_at": None, "account_status": "Live"},
        ]
        queue = build_warmup_queue(items)
        self.assertEqual([p["id"] for p in queue], ["never", "valid", "bad"])


class TestRunWarmupQueue(unittest.TestCase):
    def test_empty_queue(self) -> None:
        summary = run_warmup_queue([], lambda p: {"ok": True})
        self.assertEqual(
            summary,
            {"ok": 0, "failed": 0, "skipped": 0, "total": 0, "stopped": False, "results": []},
        )

    def test_bounded_concurrency_and_progress_and_outcomes(self) -> None:
        profiles = [
            {"id": "p1", "name": "One"},
            {"id": "p2", "name": "Two"},
            {"id": "p3", "name": "Three"},
            {"id": "p4", "name": "Four"},
            {"id": "p5", "name": "Five"},
        ]
        lock = threading.Lock()
        active = 0
        peak_active = 0
        progress_events: list[dict] = []

        def runner(profile: dict) -> dict | bool:
            nonlocal active, peak_active
            with lock:
                active += 1
                peak_active = max(peak_active, active)
            try:
                time.sleep(0.03)
                pid = profile["id"]
                if pid == "p2":
                    return {"ok": False, "error": "login required"}
                if pid == "p3":
                    raise RuntimeError("browser crashed")
                if pid == "p4":
                    return {"ok": False, "skipped": True, "error": "manual skip"}
                if pid == "p5":
                    return True
                return {"ok": True, "steps": 5}
            finally:
                with lock:
                    active -= 1

        summary = run_warmup_queue(
            profiles,
            runner,
            max_concurrent=2,
            on_progress=progress_events.append,
        )

        self.assertLessEqual(peak_active, 2)
        self.assertEqual(summary["total"], 5)
        self.assertEqual(summary["ok"], 2)
        self.assertEqual(summary["failed"], 2)
        self.assertEqual(summary["skipped"], 1)
        self.assertFalse(summary["stopped"])
        self.assertEqual([r["profile_id"] for r in summary["results"]], ["p1", "p2", "p3", "p4", "p5"])
        self.assertEqual([r["status"] for r in summary["results"]], ["ok", "failed", "failed", "skipped", "ok"])
        self.assertIn("browser crashed", summary["results"][2]["error"])
        self.assertEqual(len(progress_events), 5)
        self.assertEqual(progress_events[-1]["completed"], 5)
        self.assertEqual(progress_events[-1]["total"], 5)

    def test_stop_event_skips_unstarted_profiles(self) -> None:
        profiles = [{"id": f"p{i}", "name": f"Profile {i}"} for i in range(6)]
        stop_event = threading.Event()
        ran: list[str] = []
        lock = threading.Lock()

        def runner(profile: dict) -> dict:
            with lock:
                ran.append(profile["id"])
            stop_event.set()
            time.sleep(0.02)
            return {"ok": True}

        summary = run_warmup_queue(profiles, runner, max_concurrent=1, stop_event=stop_event)
        self.assertTrue(summary["stopped"])
        self.assertEqual(summary["ok"], 1)
        self.assertEqual(summary["failed"], 0)
        self.assertEqual(summary["skipped"], 5)
        self.assertEqual(len(ran), 1)

    def test_pre_set_stop_event_skips_all(self) -> None:
        profiles = [{"id": "p1"}, {"id": "p2"}]
        stop_event = threading.Event()
        stop_event.set()
        called = False

        def runner(profile: dict) -> dict:
            nonlocal called
            called = True
            return {"ok": True}

        summary = run_warmup_queue(profiles, runner, max_concurrent=2, stop_event=stop_event)
        self.assertFalse(called)
        self.assertTrue(summary["stopped"])
        self.assertEqual(summary["ok"], 0)
        self.assertEqual(summary["skipped"], 2)

    def test_non_callable_runner_raises(self) -> None:
        with self.assertRaises(TypeError):
            run_warmup_queue([{"id": "p1"}], "not_callable")  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
