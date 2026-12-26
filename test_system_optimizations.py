"""Unit tests for v6.2.0 system optimizations, proxy safety, cache cleaning, and modularization."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import api_server
import cloak_mcp_server as mcp
import creator_ops as ops
import manager_core as core


class TestCacheCleanerAndLogRotation(unittest.TestCase):
    def test_clean_profile_caches_preserves_sessions_and_skips_locked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p1 = root / "prof-open-test"
            p2 = root / "prof-locked"

            # Profile 1: closed with cache + session files
            (p1 / "Default" / "Cache").mkdir(parents=True)
            (p1 / "Default" / "Cache" / "blob.bin").write_bytes(b"A" * 4096)
            (p1 / "Default" / "Code Cache").mkdir(parents=True)
            (p1 / "Default" / "Code Cache" / "js.bin").write_bytes(b"B" * 2048)
            (p1 / "Default" / "Service Worker" / "CacheStorage").mkdir(parents=True)
            (p1 / "Default" / "Service Worker" / "CacheStorage" / "sw.bin").write_bytes(b"C" * 1024)
            (p1 / "Default" / "Network").mkdir(parents=True)
            cookies = p1 / "Default" / "Network" / "Cookies"
            cookies.write_bytes(b"cookie-data")
            (p1 / "Default" / "Local Storage").mkdir(parents=True)
            ls_file = p1 / "Default" / "Local Storage" / "state.ldb"
            ls_file.write_bytes(b"ls-data")

            # Profile 2: locked via SingletonLock
            (p2 / "Default" / "Cache").mkdir(parents=True)
            locked_blob = p2 / "Default" / "Cache" / "keep.bin"
            locked_blob.write_bytes(b"Z" * 1024)
            (p2 / "SingletonLock").write_text("1234", encoding="utf-8")

            dry = core.clean_profile_caches(dry_run=True, profile_root=root)
            self.assertEqual(dry["cleaned_profiles"], 1)
            self.assertEqual(dry["reclaimed_bytes"], 7168)
            self.assertEqual(dry["skipped_locked"], ["prof-locked"])
            self.assertTrue((p1 / "Default" / "Cache" / "blob.bin").exists())

            real = core.clean_profile_caches(dry_run=False, profile_root=root)
            self.assertEqual(real["cleaned_profiles"], 1)
            self.assertEqual(real["reclaimed_bytes"], 7168)
            self.assertFalse((p1 / "Default" / "Cache").exists())
            self.assertFalse((p1 / "Default" / "Code Cache").exists())
            self.assertFalse((p1 / "Default" / "Service Worker" / "CacheStorage").exists())
            # Sessions preserved
            self.assertEqual(cookies.read_bytes(), b"cookie-data")
            self.assertEqual(ls_file.read_bytes(), b"ls-data")
            # Locked profile untouched
            self.assertTrue(locked_blob.exists())

    def test_rotate_jsonl_if_needed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "test.jsonl"
            log.write_text("x" * 2048, encoding="utf-8")
            self.assertFalse(core.rotate_jsonl_if_needed(log, max_bytes=4096, keep_files=2))
            self.assertTrue(core.rotate_jsonl_if_needed(log, max_bytes=1024, keep_files=2))
            self.assertFalse(log.exists())
            self.assertTrue((Path(tmp) / "test.jsonl.1").exists())

            # Rotate twice more -> keep_files=2 caps at .2
            log.write_text("y" * 2048, encoding="utf-8")
            self.assertTrue(core.rotate_jsonl_if_needed(log, max_bytes=1024, keep_files=2))
            log.write_text("z" * 2048, encoding="utf-8")
            self.assertTrue(core.rotate_jsonl_if_needed(log, max_bytes=1024, keep_files=2))
            self.assertTrue((Path(tmp) / "test.jsonl.1").exists())
            self.assertTrue((Path(tmp) / "test.jsonl.2").exists())
            self.assertFalse((Path(tmp) / "test.jsonl.3").exists())

    def test_clear_stale_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = core.ProfileStore(Path(tmp) / "profiles.json")
            p1 = store.upsert({"name": "Beta", "last_error": "warn"})
            p2 = store.upsert({"name": "Alpha", "last_error": ""})
            self.assertEqual(core.clear_stale_errors(store), 1)
            self.assertEqual(store.get(p1["id"])["last_error"], "")
            self.assertEqual(store.get(p2["id"])["last_error"], "")


class TestStandaloneProxySafetyAndLedgerPerformance(unittest.TestCase):
    def test_standalone_proxy_fail_closed_and_unauth_proxy_flag(self) -> None:
        mgr = mcp.StandaloneBrowserManager()
        # Missing proxy_id must fail closed
        with self.assertRaises(RuntimeError):
            mgr.start({"id": "00000000-0000-0000-0000-000000000001", "proxy_id": "missing-id", "fingerprint_seed": 12345}, proxy_item=None)

        # Invalid proxy_server must fail closed
        with self.assertRaises(RuntimeError):
            mgr._resolve_proxy({"proxy_id": "px1"}, {"id": "px1", "proxy_server": ""})

        # Unauthenticated proxy passes --proxy-server to Chromium subprocess
        captured_cmd: list[str] = []

        def fake_popen(cmd, **kwargs):
            captured_cmd.extend(cmd)
            m = MagicMock()
            m.poll.return_value = None
            return m

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(core, "PROFILE_ROOT", Path(tmp)),
            patch.object(core, "resolve_browser_binary", return_value={"installed": True, "kind": "chromium_legacy", "binary_path": __file__}),
            patch.object(core, "sync_profile_bookmarks"),
            patch("duzk_engine.maybe_resolve_geoip", return_value=("Asia/Ho_Chi_Minh", "vi-VN", "12.34.56.78")),
            patch.object(mcp.StandaloneBrowserManager, "_probe_ws_endpoint", return_value="ws://127.0.0.1:9999/dev"),
            patch.object(mcp.subprocess, "Popen", side_effect=fake_popen),
        ):
            pid = "00000000-0000-0000-0000-000000000002"
            try:
                res = mgr.start(
                    {"id": pid, "proxy_id": "px1", "fingerprint_seed": 54321},
                    proxy_item={"id": "px1", "proxy_server": "http://12.34.56.78:8080"},
                    debug_port=9999,
                )
                self.assertTrue(res["proxy_used"])
                self.assertIn("--proxy-server=http://12.34.56.78:8080", captured_cmd)
                self.assertIn("--fingerprint-webrtc-ip=12.34.56.78", captured_cmd)
            finally:
                mgr.stop(pid)

    def test_campaign_ledger_plan_tasks_reads_file_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ledger = ops.CampaignLedger(Path(tmp) / "campaign_history.jsonl")
            ledger.record_action(
                campaign_id="c1",
                campaign_name="C1",
                profile_id="p1",
                profile_name="P1",
                platform="Facebook",
                target_url="https://fb.com/post/1",
                rendered_text="hi",
                status="ok",
            )
            campaign = {
                "id": "c1",
                "name": "C1",
                "platform": "Facebook",
                "target_urls": [f"https://fb.com/post/{i}" for i in range(1, 6)],
                "caption_template": "hello",
            }
            profiles = [{"id": f"p{i}", "name": f"P{i}", "account_status": "Live"} for i in range(1, 5)]
            with patch.object(ledger, "list_records", wraps=ledger.list_records) as spy:
                plan = ledger.plan_tasks(campaign, profiles)
                self.assertEqual(spy.call_count, 1)
                self.assertEqual(plan["skipped_duplicates"], 1)
                self.assertEqual(plan["planned_count"], 19)

    def test_app_reexports_extracted_dialogs_and_mcp_tool_count(self) -> None:
        import app

        for cls_name in (
            "LocalAPIDialog",
            "ExtensionLibraryDialog",
            "CloudSyncDialog",
            "ContentAffiliateDialog",
            "WarmupQueueDialog",
        ):
            self.assertTrue(hasattr(app, cls_name), f"Missing re-export {cls_name}")

        srv = mcp.McpStdioServer(backend=MagicMock(spec=mcp.HybridBackend))
        tool_names = {t["name"] for t in srv._tools}
        self.assertIn("clean_profile_caches", tool_names)
        self.assertIn("browser_click_ref", tool_names)
        self.assertIn("browser_extract_schema", tool_names)
        self.assertIn("get_async_task", tool_names)
        self.assertIn("browser_macros", tool_names)
        self.assertIn("browser_downloads", tool_names)
        self.assertIn("build_sticky_proxy", tool_names)
        self.assertIn("media_intake_ytdlp", tool_names)
        self.assertIn("browser_highlight_refs", tool_names)
        self.assertIn("browser_record_actions", tool_names)
        self.assertIn("run_cookie_robot", tool_names)
        self.assertIn("manage_schedules", tool_names)
        self.assertIn("get_channel_insights", tool_names)
        self.assertIn("install_mcp_config", tool_names)
        self.assertIn("diversify_fingerprints", tool_names)
        self.assertEqual(len(tool_names), 53)
        self.assertEqual(len(srv._tools), 53)

    def test_api_v2_new_parity_routes(self) -> None:
        srv = api_server.LocalAPIServer(
            host=api_server.DEFAULT_HOST,
            port=0,
            auth_token="tok",
            on_sync_platforms=lambda body: {"ok": True, "updated": 3},
            on_diversify_fingerprints=lambda body: {"ok": True, "updated": 2, "filled_missing": 1, "repaired_duplicates": 1},
            on_clean_caches=lambda body: {"ok": True, "dry_run": bool(body.get("dry_run")), "reclaimed_mb": 12.5},
            on_analytics_summary=lambda: {"ok": True, "count": 0, "channels": []},
            on_analytics_history=lambda q: {"ok": True, "count": 0, "snapshots": [], "limit": q.get("limit")},
            on_list_campaigns=lambda: {"ok": True, "count": 0, "campaigns": []},
            on_upsert_campaign=lambda body: {"ok": True, "campaign": {"name": body.get("name")}},
            on_get_warmup_schedule=lambda: {"ok": True, "schedule": {"enabled": False}},
            on_update_warmup_schedule=lambda body: {"ok": True, "schedule": body},
        )
        srv.start()
        try:
            import urllib.request, json

            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            hdrs = {"Authorization": "Bearer tok", "Content-Type": "application/json"}

            def call(method: str, path: str, body=None):
                data = json.dumps(body).encode("utf-8") if body is not None else None
                req = urllib.request.Request(f"{srv.base_url}{path}", data=data, headers=hdrs, method=method)
                with opener.open(req, timeout=5) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))

            self.assertEqual(call("POST", "/api/v2/profiles/sync-platforms", {})[1]["updated"], 3)
            self.assertEqual(call("POST", "/api/v2/profiles/diversify-fingerprints", {})[1]["updated"], 2)
            self.assertEqual(call("POST", "/api/v2/maintenance/clean-caches", {"dry_run": True})[1]["reclaimed_mb"], 12.5)
            self.assertTrue(call("GET", "/api/v2/analytics/summary")[1]["ok"])
            self.assertEqual(call("GET", "/api/v2/analytics/history?limit=10")[1]["limit"], "10")
            self.assertEqual(call("POST", "/api/v2/campaigns", {"name": "CampA"})[0], 201)
            self.assertTrue(call("GET", "/api/v2/campaigns")[1]["ok"])
            self.assertFalse(call("GET", "/api/v2/warmup-schedule")[1]["schedule"]["enabled"])
            self.assertTrue(call("POST", "/api/v2/warmup-schedule", {"enabled": True})[1]["schedule"]["enabled"])
        finally:
            srv.stop()


if __name__ == "__main__":
    unittest.main()
