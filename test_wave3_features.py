"""Wave 3 (P2) tests: Extended workflow actions, Cookie Robot presets,
secret-scrubbing Action Recorder, search macros, sticky backconnect proxy builder,
CreationTime-verified process kill, DownloadCaptureManager, yt-dlp intake,
enhanced preflight/data_health diagnostics, multi-char ToUnicode sync, and Wave 3 MCP tools.
"""

from __future__ import annotations

import ctypes
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch
import uuid

import cloak_mcp_server as mcp
import creator_ops
from duzk_engine import session_tools
import manager_core as core
import synchronizer
import workflow_core


class TestWave3WorkflowAndCookieRobot(unittest.TestCase):
    def test_cookie_robot_presets_present_and_valid(self) -> None:
        presets = {p["id"]: p for p in workflow_core.builtin_presets()}
        self.assertIn("preset-cookie-robot-vn", presets)
        self.assertIn("preset-cookie-robot-global", presets)
        for pid in ("preset-cookie-robot-vn", "preset-cookie-robot-global"):
            self.assertGreater(len(presets[pid]["steps"]), 4)
            validated = workflow_core.validate_workflow_steps(presets[pid]["steps"])
            self.assertEqual(validated, presets[pid]["steps"])

    def test_extended_actions_execute_and_switch_tabs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sample_file = Path(tmp) / "media.mp4"
            sample_file.write_bytes(b"mp4bytes")

            tab0 = MagicMock()
            tab0.url = "https://studio.youtube.com/channel"
            tab1 = MagicMock()
            tab1.url = "https://www.tiktok.com/creator"

            ctx = MagicMock()
            ctx.pages = [tab0, tab1]
            tab0.context = ctx
            tab1.context = ctx

            select_loc = MagicMock()
            upload_loc = MagicMock()
            root_loc = MagicMock()
            root_loc.aria_snapshot.return_value = '- link "Follower Count: 1,250"'

            def _tab0_loc(sel: str):
                m = MagicMock()
                m.first = select_loc if "select" in sel else upload_loc
                return m

            tab0.locator.side_effect = _tab0_loc
            tab1.locator.return_value = root_loc

            attempts = {"n": 0}

            def _flaky_click(sel: str) -> None:
                attempts["n"] += 1
                if attempts["n"] < 2:
                    raise RuntimeError("transient miss")

            tab1.click.side_effect = _flaky_click

            steps = [
                {"action": "select_option", "selector": "select#lang", "value": "vi"},
                {"action": "upload_file", "selector": "input[type=file]", "file_paths": [str(sample_file)]},
                {
                    "action": "if_url_contains",
                    "substring": "youtube",
                    "steps": [{"action": "wait_for_network_idle", "timeout_ms": 200, "idle_ms": 50}],
                },
                {"action": "switch_tab", "url_contains": "tiktok"},
                {
                    "action": "retry",
                    "attempts": 2,
                    "delay_sec": 0,
                    "steps": [{"action": "click", "selector": "#ok"}],
                },
                {
                    "action": "extract_schema",
                    "save_as": "tt_kpis",
                    "schema": {
                        "type": "object",
                        "properties": {"followers": {"type": "integer", "x-ref": "e1"}},
                        "required": ["followers"],
                    },
                },
                {"action": "assert_health", "platform": "TikTok"},
            ]

            with patch.object(creator_ops, "check_page_health_playwright", return_value={"status": "Live"}):
                res = workflow_core.execute_playwright_workflow(tab0, steps)

            self.assertTrue(res["ok"])
            self.assertEqual(res["completed"], 7)
            select_loc.select_option.assert_called_once_with(value="vi")
            upload_loc.set_input_files.assert_called_once_with(str(sample_file))
            tab1.bring_to_front.assert_called_once()
            self.assertEqual(attempts["n"], 2)
            self.assertEqual(res["extracted"][0]["save_as"], "tt_kpis")
            self.assertEqual(res["extracted"][0]["data"]["followers"], 1250)

    def test_assert_health_fails_on_checkpoint(self) -> None:
        page = MagicMock()
        with patch.object(
            creator_ops,
            "check_page_health_playwright",
            return_value={"status": "Checkpoint", "reason": "Verify identity"},
        ):
            res = workflow_core.execute_playwright_workflow(
                page, [{"action": "assert_health", "platform": "Facebook"}]
            )
        self.assertFalse(res["ok"])
        self.assertIn("Checkpoint", res["error"])


class TestSessionToolsWave3(unittest.TestCase):
    def test_recorder_scrubs_urls_masks_passwords_and_converts_workflow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rec = session_tools.WorkflowActionRecorder(Path(tmp) / "rec1", name="login-flow")
            rec.record_action(
                "goto",
                url="https://oauth.example.com/cb?code=SECRET123&access_token=TOK999&tab=main",
            )
            rec.record_action(
                "type",
                selector="input[name='email']",
                text="creator@example.com",
            )
            rec.record_action(
                "type",
                selector="input[name='password']",
                text="MySuperSecret!123",
                field_type="password",
                thumbnail_bytes=b"jpgdata",
            )
            rec.record_action("click", selector="button[type='submit']")

            events = rec.list_events()
            self.assertEqual(len(events), 4)
            self.assertNotIn("SECRET123", events[0]["url"])
            self.assertNotIn("TOK999", events[0]["url"])
            self.assertIn("access_token=REDACTED", events[0]["url"])
            self.assertIn("tab=main", events[0]["url"])
            self.assertEqual(events[2]["text"], "***REDACTED***")
            self.assertTrue(events[2]["redacted"])
            self.assertTrue((Path(tmp) / "rec1" / "0001.jpg").is_file())

            wf_steps = workflow_core.validate_workflow_steps(rec.to_workflow_steps(events))
            self.assertEqual(len(wf_steps), 4)
            self.assertEqual(wf_steps[2]["text"], "{{password}}")

    def test_macros_and_sticky_proxy_providers(self) -> None:
        self.assertIn("@tiktok_search", session_tools.get_supported_macros())
        self.assertIn("@shopee_search", session_tools.get_supported_macros())
        self.assertEqual(
            session_tools.expand_macro("@tiktok_search", "review tai nghe"),
            "https://www.tiktok.com/search?q=review%20tai%20nghe",
        )
        self.assertEqual(
            session_tools.expand_macro("@shopee_search", "iphone 16"),
            "https://shopee.vn/search?keyword=iphone%2016",
        )

        dec = session_tools.build_sticky_proxy(
            provider="decodo",
            host="gate.decodo.com",
            port=10001,
            base_username="MyAccount",
            password="p@ss!",
            country="vn",
            city="Ho Chi Minh",
            session_id="prof_01",
            session_duration_minutes=30,
        )
        self.assertEqual(
            dec["username"],
            "user-myaccount-country-vn-city-ho_chi_minh-session-prof_01-sessionduration-30",
        )
        self.assertIn("p%40ss%21@gate.decodo.com:10001", dec["proxy_url"])

    def test_verified_process_kill_and_page_lease(self) -> None:
        runner = MagicMock()
        with (
            patch.object(session_tools.os, "name", "nt"),
            patch.object(session_tools, "get_process_creation_time", return_value=999999),
        ):
            # Mismatched creation time MUST refuse to execute taskkill
            ok_mismatch = session_tools.kill_process_tree_verified(
                12345, expected_creation_time=111111, runner=runner
            )
            self.assertFalse(ok_mismatch)
            runner.assert_not_called()

            # Exact match proceeds with taskkill /T /F
            runner.return_value = MagicMock(returncode=0)
            ok_match = session_tools.kill_process_tree_verified(
                12345, expected_creation_time=999999, runner=runner
            )
            self.assertTrue(ok_match)
            runner.assert_called_once()
            cmd_arg = runner.call_args[0][0]
            self.assertEqual(cmd_arg[:4], ["taskkill.exe", "/PID", "12345", "/T"])

        tracker = session_tools.PageLeaseTracker()
        lease = tracker.acquire("p1")
        self.assertEqual(tracker.active_count("p1"), 1)
        tracker.release(lease)
        self.assertEqual(tracker.active_count("p1"), 0)

    def test_downloads_capture_and_ytdlp_safety(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mgr = session_tools.DownloadCaptureManager(Path(tmp) / "dls", ttl_sec=60.0)
            rec = mgr.register_bytes("p1", "stat:report?.csv", b"col1,col2\n1,2\n")
            self.assertEqual(rec["filename"], "stat_report_.csv")
            self.assertEqual(rec["mime_type"], "text/csv")
            self.assertEqual(len(rec["sha256"]), 64)
            self.assertTrue(Path(rec["path"]).is_file())
            self.assertEqual(len(mgr.list_downloads("p1")), 1)

            # Force expire & cleanup
            mgr._records["p1"][0]["expires_at"] = time.time() - 5
            removed = mgr.cleanup_expired("p1")
            self.assertEqual(removed, 1)
            self.assertFalse(Path(rec["path"]).exists())

            # yt-dlp rejects unsafe schemes
            with self.assertRaises(ValueError):
                session_tools.download_media_ytdlp("file:///etc/passwd", output_dir=tmp)

            # yt-dlp missing binary fails cleanly without crash
            no_bin = session_tools.download_media_ytdlp(
                "https://www.tiktok.com/@a/video/123",
                output_dir=tmp,
                executable="",
            )
            with patch.object(session_tools.shutil, "which", return_value=None):
                no_bin = session_tools.download_media_ytdlp(
                    "https://www.tiktok.com/@a/video/123", output_dir=tmp
                )
            self.assertFalse(no_bin["ok"])
            self.assertIn("yt-dlp", no_bin["error"])

            # Mocked successful yt-dlp call computes SHA-256 & includes --proxy
            vid = Path(tmp) / "clip_123.mp4"
            vid.write_bytes(b"video-data")
            fake_runner = MagicMock(return_value=MagicMock(returncode=0, stdout=str(vid) + "\n", stderr=""))
            ok_dl = session_tools.download_media_ytdlp(
                "https://www.tiktok.com/@a/video/123",
                output_dir=tmp,
                proxy_url="http://127.0.0.1:8080",
                executable="yt-dlp",
                runner=fake_runner,
            )
            self.assertTrue(ok_dl["ok"])
            self.assertTrue(ok_dl["proxy_used"])
            self.assertEqual(len(ok_dl["sha256"]), 64)
            cmd_used = fake_runner.call_args[0][0]
            self.assertIn("--no-playlist", cmd_used)
            self.assertIn("--proxy", cmd_used)


class TestHealthPreflightAndImeSync(unittest.TestCase):
    def test_data_health_and_preflight_detect_drift_and_broken_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_root = root / "data"
            prof_root = data_root / "profiles"
            pid = str(uuid.uuid4())
            pdir = prof_root / pid
            pdir.mkdir(parents=True)
            # Metadata seed=22222 vs disk seed=33333 -> seed_file_drift
            (pdir / ".duzkbrowser-seed").write_text("33333\n", encoding="ascii")

            store = core.ProfileStore(data_root / "profiles.json")
            store.profiles = [
                {
                    "id": pid,
                    "name": "Drift Profile",
                    "fingerprint_seed": 22222,
                    "fp_brand_version": "130",
                    "fonts_dir": str(root / "nonexistent_fonts"),
                    "extensions": [str(root / "missing_ext_folder")],
                }
            ]
            pstore = core.ProxyStore(data_root / "proxies.json")

            health = core.data_health_report(
                store, pstore, profile_root=prof_root, snapshot_root=data_root / "snaps", data_root=data_root
            )
            codes = {i["code"] for i in health["issues"]}
            self.assertIn("seed_file_drift", codes)
            self.assertIn("broken_extension_path", codes)

            pre = core.preflight_profile(
                store.profiles[0],
                [],
                store.profiles,
                system_info={"binary": {"installed": True, "version": "146.0.7680.177.5"}, "disk_free_gb": 50},
            )
            pre_codes = {i["code"] for i in pre["issues"]}
            self.assertIn("brand_version_drift", pre_codes)
            self.assertIn("missing_fonts_dir", pre_codes)

            # Chrome/Edge major drift triggers warning, while Opera/Brave independent versions do not
            chrome_stale = {**core.default_profile(), "id": "c1", "fingerprint_seed": 11111, "fp_brand": "Chrome", "fp_brand_version": "130.0.0.0"}
            opera_valid = {**core.default_profile(), "id": "o1", "fingerprint_seed": 11112, "fp_brand": "Opera", "fp_brand_version": "131.0.5920.41"}
            brave_valid = {**core.default_profile(), "id": "b1", "fingerprint_seed": 11113, "fp_brand": "Brave", "fp_brand_version": "1.90.146"}
            sys_150 = {"binary": {"installed": True, "version": "158.0.8127.107", "core_version": "150.0.7871.186"}, "disk_free_gb": 50}
            self.assertIn(
                "brand_version_drift",
                {i["code"] for i in core.preflight_profile(chrome_stale, [], [], system_info=sys_150)["issues"]},
            )
            self.assertNotIn(
                "brand_version_drift",
                {i["code"] for i in core.preflight_profile(opera_valid, [], [], system_info=sys_150)["issues"]},
            )
            self.assertNotIn(
                "brand_version_drift",
                {i["code"] for i in core.preflight_profile(brave_valid, [], [], system_info=sys_150)["issues"]},
            )

    def test_synchronizer_emits_multi_char_unicode_output(self) -> None:
        sync = synchronizer.WindowSynchronizer()
        fake_user32 = MagicMock()

        def _to_unicode(vk, scan, kb_state, buf, buf_size, flags):
            # Simulate 2-char IME / dead-key composition
            buf.value = "a\u0302"
            return 2

        fake_user32.ToUnicode.side_effect = _to_unicode
        with patch.object(synchronizer, "user32", fake_user32), patch.object(
            sync, "broadcast_char", return_value=1
        ) as mock_bcast:
            sync._emit_char_if_printable(0x41, 0x1E)
        self.assertEqual([c.args[0] for c in mock_bcast.call_args_list], ["a", "\u0302"])


class TestWave3McpTools(unittest.TestCase):
    def test_wave3_tools_dispatch_with_structured_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            backend = mcp.HybridBackend(
                data_root=Path(tmp),
                profile_store_factory=lambda: core.ProfileStore(Path(tmp) / "profiles.json"),
                proxy_store_factory=lambda: core.ProxyStore(Path(tmp) / "proxies.json"),
            )
            srv = mcp.McpStdioServer(backend=backend)

            m_res = srv._call_tool("browser_macros", {"action": "expand", "macro": "@youtube_search", "query": "lofi"})
            self.assertEqual(
                m_res["structuredContent"]["url"],
                "https://www.youtube.com/results?search_query=lofi",
            )

            p_res = srv._call_tool(
                "build_sticky_proxy",
                {
                    "provider": "oxylabs",
                    "host": "pr.oxylabs.io",
                    "port": 7777,
                    "base_username": "team1",
                    "password": "pw",
                    "country": "us",
                    "session_id": "abc",
                },
            )
            self.assertEqual(p_res["structuredContent"]["username"], "customer-team1-cc-us-sessid-abc")

            d_res = srv._call_tool("browser_downloads", {"action": "list"})
            self.assertEqual(d_res["structuredContent"]["count"], 0)


if __name__ == "__main__":
    unittest.main()
