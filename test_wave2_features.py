"""Wave 2 (P1) tests: ARIA [eN] + x-ref extraction, MCP 2026 & Streamable HTTP,
network-intercept analytics, Slate/Draft.js editor helper, PROCESSING idempotency,
and cross-run per-account rate limiting.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta
import http.client
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

import analytics_core
import api_server
import cloak_mcp_server as mcp
import creator_ops
from duzk_engine import aria_snapshot as aria


class TestAriaSnapshotAndXRef(unittest.TestCase):
    def test_annotate_assigns_refs_and_skips_datepickers(self) -> None:
        raw_yaml = "\n".join(
            [
                '- heading "Creator Studio" [level=1]',
                '- textbox "Write caption"',
                '- button "DatePicker"',
                '- button "Publish"',
                '- button "Publish"',
                "- 'link \"Followers: 42,500\"':",
                "- 'link \"Bob''s Store: Promo\"':",
                '- link "Analytics"',
            ]
        )
        annotated, refs = aria.annotate_aria_snapshot(raw_yaml)
        self.assertIn('[e1]', annotated)
        self.assertIn('[e2]', annotated)
        self.assertIn('[e3]', annotated)
        self.assertIn('[e4]', annotated)
        self.assertIn('[e5]', annotated)
        self.assertIn('[e6]', annotated)
        self.assertNotIn('DatePicker" [e', annotated)
        self.assertEqual(refs["e1"], {"role": "textbox", "name": "Write caption", "nth": 0})
        self.assertEqual(refs["e2"], {"role": "button", "name": "Publish", "nth": 0})
        self.assertEqual(refs["e3"], {"role": "button", "name": "Publish", "nth": 1})
        self.assertEqual(refs["e4"], {"role": "link", "name": "Followers: 42,500", "nth": 0})
        self.assertEqual(refs["e5"], {"role": "link", "name": "Bob's Store: Promo", "nth": 0})
        self.assertEqual(refs["e6"], {"role": "link", "name": "Analytics", "nth": 0})

    def test_extract_deterministic_coerces_types_and_validates_required(self) -> None:
        refs = {
            "e1": {"role": "link", "name": "Channel Views: 12,450", "nth": 0},
            "e2": {"role": "button", "name": "42", "nth": 0},
            "e3": {"role": "switch", "name": "true", "nth": 0},
        }
        schema = {
            "type": "object",
            "properties": {
                "views": {"type": "number", "x-ref": "e1"},
                "videos": {"type": "integer", "x-ref": "e2"},
                "monetized": {"type": "boolean", "x-ref": "e3"},
            },
            "required": ["views", "videos"],
        }
        out = aria.extract_deterministic(schema, refs)
        self.assertEqual(out["views"], 12450.0)
        self.assertEqual(out["videos"], 42)
        self.assertIs(out["monetized"], True)

        bad_schema = {
            "type": "object",
            "properties": {"missing_field": {"type": "string", "x-ref": "e99"}},
            "required": ["missing_field"],
        }
        with self.assertRaises(ValueError):
            aria.extract_deterministic(bad_schema, refs)

    def test_wait_for_network_idle_page_settles_after_requests(self) -> None:
        class _FakePage:
            def __init__(self) -> None:
                self.listeners: dict[str, list[object]] = {}

            def on(self, evt: str, fn: object) -> None:
                self.listeners.setdefault(evt, []).append(fn)

            def remove_listener(self, evt: str, fn: object) -> None:
                if evt in self.listeners and fn in self.listeners[evt]:
                    self.listeners[evt].remove(fn)

            def emit(self, evt: str, req: object) -> None:
                for fn in list(self.listeners.get(evt, [])):
                    fn(req)  # type: ignore[misc]

        page = _FakePage()
        req = object()

        def _trigger() -> None:
            time.sleep(0.05)
            page.emit("request", req)
            time.sleep(0.06)
            page.emit("requestfinished", req)

        t = threading.Thread(target=_trigger, daemon=True)
        t.start()
        res = aria.wait_for_network_idle_page(page, timeout_ms=1500, idle_ms=120)
        t.join(timeout=1.0)
        self.assertTrue(res["ok"])
        self.assertTrue(res["settled"])
        self.assertEqual(res["requests_seen"], 1)
        self.assertEqual(res["pending_count"], 0)


class TestCdpAriaGuardsAndMcp2026(unittest.TestCase):
    def test_click_ref_stale_role_and_name_guard(self) -> None:
        ctrl = mcp.CdpPageController()
        fake_page = MagicMock()
        fake_page.url = "https://example.com"
        fake_root = MagicMock()
        fake_root.aria_snapshot.return_value = '- button "Publish Post"'
        fake_page.locator.return_value = fake_root
        target_loc = MagicMock()
        fake_page.get_by_role.return_value.nth.return_value = target_loc

        @contextmanager
        def _fake_cdp(port, ws):
            yield MagicMock()

        ctrl._cdp_browser = _fake_cdp  # type: ignore[method-assign]
        ctrl._pick_page = lambda browser, tab_index=None: (fake_page, [fake_page])  # type: ignore[method-assign]

        # Wrong role triggers stale-ref ValueError
        with self.assertRaises(ValueError):
            ctrl.click_ref(debug_port=9222, ws_endpoint=None, ref="e1", expected_role="link")

        # Wrong accessible name triggers stale-ref ValueError
        with self.assertRaises(ValueError):
            ctrl.click_ref(
                debug_port=9222,
                ws_endpoint=None,
                ref="e1",
                expected_role="button",
                expected_accessible_name="Delete",
            )

        # Matching role & accessible name clicks resolved locator
        res = ctrl.click_ref(
            debug_port=9222,
            ws_endpoint=None,
            ref="e1",
            expected_role="button",
            expected_accessible_name="publish",
        )
        self.assertTrue(res["ok"])
        fake_page.get_by_role.assert_called_with("button", name="Publish Post", exact=True)
        target_loc.click.assert_called_once()

    def test_cdp_browser_contextmanager_propagates_body_error_without_double_yield(self) -> None:
        ctrl = mcp.CdpPageController()
        fake_pw = MagicMock()
        fake_pw.__enter__.return_value.chromium.connect_over_cdp.return_value = MagicMock()
        with patch("playwright.sync_api.sync_playwright", return_value=fake_pw):
            with self.assertRaises(ValueError):
                with ctrl._cdp_browser(9222, None, retries=2):
                    raise ValueError("stale ref inside block")
        self.assertEqual(fake_pw.__enter__.return_value.chromium.connect_over_cdp.call_count, 1)

    def test_mcp_2026_output_schema_parity_and_async_tasks(self) -> None:
        backend = MagicMock(spec=mcp.HybridBackend)
        backend.mode.return_value = "standalone"
        backend.health_check.return_value = {
            "ok": True,
            "mode": "standalone",
            "app_version": "7.1.0",
            "total_profiles": 32,
            "running_profiles": 0,
            "browser_ready": True,
        }
        backend.run_campaign.return_value = {
            "ok": True,
            "campaign_id": "camp-1",
            "total": 2,
            "ok_count": 2,
            "failed_count": 0,
            "skipped_count": 0,
        }

        srv = mcp.McpStdioServer(backend=backend)
        init_resp = srv.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2026-07-28"}}
        )
        self.assertIsNotNone(init_resp)
        assert init_resp is not None
        self.assertEqual(init_resp["result"]["protocolVersion"], "2026-07-28")
        self.assertIn("tasks", init_resp["result"]["capabilities"])

        # outputSchema + structuredContent check
        tools_list = srv.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        assert tools_list is not None
        tool_map = {t["name"]: t for t in tools_list["result"]["tools"]}
        for required_tool in (
            "health_check",
            "find_profiles",
            "browser_snapshot",
            "browser_click_ref",
            "browser_type_ref",
            "browser_extract_schema",
            "browser_upload_file",
            "browser_wait_for_network_idle",
            "get_async_task",
        ):
            self.assertIn(required_tool, tool_map)
        self.assertIn("outputSchema", tool_map["health_check"])
        self.assertIn("outputSchema", tool_map["browser_extract_schema"])

        hc_resp = srv.handle_message(
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "health_check", "arguments": {}}}
        )
        assert hc_resp is not None
        self.assertEqual(hc_resp["result"]["structuredContent"]["total_profiles"], 32)

        # Native MCP params.task execution + tasks/list + tasks/get + tasks/result
        async_resp = srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "run_campaign", "arguments": {"campaign_id": "camp-1"}, "task": {"ttl": 60000}},
            }
        )
        assert async_resp is not None
        task_id = async_resp["result"]["task"]["taskId"]
        list_resp = srv.handle_message({"jsonrpc": "2.0", "id": 5, "method": "tasks/list"})
        assert list_resp is not None
        self.assertTrue(any(t["taskId"] == task_id for t in list_resp["result"]["tasks"]))

        res_resp = srv.handle_message(
            {"jsonrpc": "2.0", "id": 6, "method": "tasks/result", "params": {"taskId": task_id, "waitTimeoutSec": 5.0}}
        )
        assert res_resp is not None
        self.assertFalse(res_resp["result"]["isError"])
        self.assertEqual(res_resp["result"]["structuredContent"]["campaign_id"], "camp-1")
        self.assertEqual(res_resp["result"]["_meta"]["io.modelcontextprotocol/related-task"]["taskId"], task_id)

        # Cancel slow task
        gate = threading.Event()

        def _slow_scan(*args, **kwargs):
            gate.wait(timeout=2.0)
            return {"ok": True}

        backend.scan_accounts.side_effect = _slow_scan
        tool_async = srv._call_tool("scan_accounts", {"async_task": True})
        slow_id = tool_async["structuredContent"]["task"]["taskId"]
        cancel_resp = srv.handle_message(
            {"jsonrpc": "2.0", "id": 7, "method": "tasks/cancel", "params": {"taskId": slow_id}}
        )
        assert cancel_resp is not None
        self.assertEqual(cancel_resp["result"]["status"], "cancelled")
        gate.set()

        # Verify TOOL_REST_PARITY maps cleanly to real MCP tools and real REST schema endpoints
        rest_endpoints = {(ep["method"], ep["path"]) for ep in api_server.build_api_schema()["endpoints"]}
        for tname, http_method, http_path in mcp.TOOL_REST_PARITY:
            self.assertIn(tname, tool_map, f"Missing MCP tool in TOOL_REST_PARITY: {tname}")
            self.assertIn((http_method, http_path), rest_endpoints, f"Missing REST endpoint for {tname}: {http_method} {http_path}")


class TestStreamableHttpMcpEndpoint(unittest.TestCase):
    def test_mcp_http_auth_origin_batch_and_notification(self) -> None:
        backend = MagicMock(spec=mcp.HybridBackend)
        backend.mode.return_value = "standalone"
        mcp_srv = mcp.McpStdioServer(backend=backend)
        api = api_server.LocalAPIServer(
            host="127.0.0.1",
            port=0,
            on_mcp_request=mcp_srv.handle_message,
            auth_token="secret-wave2-token",
        )
        port = api.start()
        try:
            # 1) Unauthenticated -> 401
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("POST", "/mcp", body=b'{"jsonrpc":"2.0","id":1,"method":"ping"}')
            r1 = conn.getresponse()
            r1.read()
            self.assertEqual(r1.status, 401)
            conn.close()

            # 2) Bad Origin -> 403
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request(
                "GET",
                "/mcp",
                headers={"Authorization": "Bearer secret-wave2-token", "Origin": "https://evil.example"},
            )
            r2 = conn.getresponse()
            r2.read()
            self.assertEqual(r2.status, 403)
            conn.close()

            # 3) Valid GET /mcp
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/mcp", headers={"Authorization": "Bearer secret-wave2-token"})
            r3 = conn.getresponse()
            body3 = json.loads(r3.read().decode("utf-8"))
            self.assertEqual(r3.status, 200)
            self.assertEqual(body3["transport"], "streamable-http")
            conn.close()

            # 4) Notification -> 202 Accepted
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request(
                "POST",
                "/mcp",
                body=b'{"jsonrpc":"2.0","method":"notifications/initialized"}',
                headers={"Authorization": "Bearer secret-wave2-token", "Content-Type": "application/json"},
            )
            r4 = conn.getresponse()
            r4.read()
            self.assertEqual(r4.status, 202)
            conn.close()

            # 5) JSON-RPC Batch array
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            batch_body = json.dumps(
                [
                    {"jsonrpc": "2.0", "id": 10, "method": "initialize", "params": {"protocolVersion": "2026-07-28"}},
                    {"jsonrpc": "2.0", "id": 11, "method": "ping"},
                ]
            ).encode("utf-8")
            conn.request(
                "POST",
                "/mcp",
                body=batch_body,
                headers={"Authorization": "Bearer secret-wave2-token", "Content-Type": "application/json"},
            )
            r5 = conn.getresponse()
            body5 = json.loads(r5.read().decode("utf-8"))
            self.assertEqual(r5.status, 200)
            self.assertEqual(len(body5), 2)
            self.assertEqual(body5[0]["result"]["protocolVersion"], "2026-07-28")
            self.assertEqual(body5[1]["result"], {})
            conn.close()
        finally:
            api.stop()


class TestNetworkInterceptAnalytics(unittest.TestCase):
    def test_platform_json_parsers(self) -> None:
        tt = analytics_core.extract_tiktok_metrics_from_json(
            {"userInfo": {"stats": {"followerCount": 18200, "heartCount": "94.5K", "videoCount": 63, "playCount": 510000}}}
        )
        self.assertEqual(tt, {"followers": 18200, "views": 510000, "likes": 94500, "videos": 63})

        yt = analytics_core.extract_youtube_metrics_from_json(
            {"channel": {"subscriberCount": "1.25M", "viewCount": 42000000, "videoCount": 320, "likeCount": 880000}}
        )
        self.assertEqual(yt, {"followers": 1250000, "views": 42000000, "likes": 880000, "videos": 320})

        fb = analytics_core.extract_facebook_metrics_from_json(
            {"data": {"page": {"followers_count": 5500, "video_views": 120000, "reactions_count": 3200, "reels_count": 19}}}
        )
        self.assertEqual(fb, {"followers": 5500, "views": 120000, "likes": 3200, "videos": 19})

    def test_collect_channel_metrics_prefers_network_json_over_dom(self) -> None:
        class _FakeResp:
            status = 200
            url = "https://studio.tiktok.com/api/creator/stats"
            headers = {"content-type": "application/json"}

            def text(self) -> str:
                return json.dumps({"stats": {"followerCount": 9100, "video_views": 250000}})

        class _FakePage:
            url = "https://studio.tiktok.com/"

            def __init__(self) -> None:
                self._handlers: dict[str, list[object]] = {}

            def on(self, evt: str, fn: object) -> None:
                self._handlers.setdefault(evt, []).append(fn)

            def remove_listener(self, evt: str, fn: object) -> None:
                if evt in self._handlers and fn in self._handlers[evt]:
                    self._handlers[evt].remove(fn)

            def goto(self, *args, **kwargs) -> None:
                for fn in list(self._handlers.get("response", [])):
                    fn(_FakeResp())  # type: ignore[misc]

            def wait_for_timeout(self, ms: int) -> None:
                pass

            def evaluate(self, script: str) -> str:
                # DOM gives likes fallback + lower follower count; network JSON wins on followers/views
                return "Followers 8.0K Likes 12.5K"

            def close(self) -> None:
                pass

        fake_page = _FakePage()
        fake_ctx = MagicMock()
        fake_ctx.new_page.return_value = fake_page
        fake_browser = MagicMock()
        fake_browser.contexts = [fake_ctx]
        fake_pw = MagicMock()
        fake_pw.__enter__.return_value.chromium.connect_over_cdp.return_value = fake_browser

        with (
            patch("playwright.sync_api.sync_playwright", return_value=fake_pw),
            patch.object(creator_ops, "check_page_health_playwright", return_value={"status": "Live"}),
        ):
            res = analytics_core.collect_channel_metrics_via_cdp(
                profile={"id": "p-tt", "name": "TikTok 01"},
                platform="TikTok Studio",
                debug_port=9222,
            )

        self.assertTrue(res["ok"])
        self.assertEqual(res["followers"], 9100)
        self.assertEqual(res["views"], 250000)
        self.assertEqual(res["likes"], 12500)
        self.assertEqual(res["raw_metrics"]["source"], "mixed")
        self.assertEqual(res["raw_metrics"]["network_responses_captured"], 1)


class TestCreatorSafetyAndRichEditor(unittest.TestCase):
    def test_processing_idempotency_state_and_ttl_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ledger = creator_ops.CampaignLedger(Path(tmp) / "campaign_history.jsonl")
            ok1, key1 = ledger.begin_action("p1", "https://fb.com/post/1/", campaign_id="c1", processing_ttl_sec=600)
            self.assertTrue(ok1)
            # Duplicate while in-flight is rejected without touching JSONL rows
            ok2, reason2 = ledger.begin_action("p1", "https://fb.com/post/1", campaign_id="c1", processing_ttl_sec=600)
            self.assertFalse(ok2)
            self.assertEqual(reason2, "in_flight")
            self.assertEqual(len(ledger.list_records()), 0)

            # Force stale timestamp to test TTL crash recovery
            with ledger._lock:
                st = ledger._load_states_locked()
                st[key1]["updated_at"] = time.time() - 700
                ledger._save_states_locked(st)

            ok3, key3 = ledger.begin_action("p1", "https://fb.com/post/1", campaign_id="c1", processing_ttl_sec=600)
            self.assertTrue(ok3)
            self.assertEqual(key3, key1)
            ledger.complete_action(key3, status="ok")
            ok4, reason4 = ledger.begin_action("p1", "https://fb.com/post/1", campaign_id="c1")
            self.assertFalse(ok4)
            self.assertEqual(reason4, "already_completed")

    def test_cross_run_rate_limiter_cooldown_and_daily_cap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ledger = creator_ops.CampaignLedger(Path(tmp) / "campaign_history.jsonl")
            now = datetime.now()
            ledger.record_action(
                campaign_id="c0",
                campaign_name="C0",
                profile_id="p1",
                profile_name="P1",
                platform="Facebook",
                target_url="https://fb.com/1",
                rendered_text="hi",
                status="ok",
            )
            # Within 120s cooldown
            allowed, retry_s, _ = ledger.check_account_rate_limit(
                "p1", platform="Facebook", min_interval_seconds=120, now=now + timedelta(seconds=10)
            )
            self.assertFalse(allowed)
            self.assertGreater(retry_s, 90)

            # After cooldown elapsed -> allowed unless daily cap hit
            allowed_after, _, _ = ledger.check_account_rate_limit(
                "p1", platform="Facebook", min_interval_seconds=120, max_daily_posts=5, now=now + timedelta(seconds=130)
            )
            self.assertTrue(allowed_after)

            # Daily cap reached (1/1)
            allowed_cap, retry_cap, _ = ledger.check_account_rate_limit(
                "p1", platform="Facebook", min_interval_seconds=0, max_daily_posts=1, now=now + timedelta(seconds=130)
            )
            self.assertFalse(allowed_cap)
            self.assertGreater(retry_cap, 0)

    def test_run_campaign_tasks_enforces_rate_limiter_integration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ledger = creator_ops.CampaignLedger(Path(tmp) / "campaign_history.jsonl")
            ledger.record_action(
                campaign_id="c-prev",
                campaign_name="Prev",
                profile_id="p1",
                profile_name="P1",
                platform="Facebook",
                target_url="https://fb.com/prev",
                rendered_text="hi",
                status="ok",
            )
            camp = {
                "id": "c-new",
                "name": "New",
                "platform": "Facebook",
                "profile_ids": ["p1"],
                "target_urls": ["https://fb.com/next"],
                "caption_template": "hello",
                "delay_min_sec": 0,
                "delay_max_sec": 0,
            }
            calls: list[str] = []
            res = creator_ops.run_campaign_tasks(
                camp,
                [{"id": "p1", "name": "P1", "account_status": "Live"}],
                ledger=ledger,
                runner_fn=lambda t: calls.append(t["target_url"]) or {"ok": True},
                max_concurrent=1,
                max_daily_posts=1,
            )
            self.assertEqual(calls, [])
            self.assertEqual(res["skipped_count"], 1)
            self.assertTrue(res["results"][0]["result"].get("rate_limited"))

    def test_fill_rich_editor_playwright_contract(self) -> None:
        mock_page = MagicMock()
        mock_loc = MagicMock()
        mock_loc.evaluate.return_value = {"ok": True, "mode": "slate_execCommand", "verified": True}
        self.assertTrue(creator_ops.fill_rich_editor_playwright(mock_page, mock_loc, "Caption Slate"))

        # Mock returning non-dict (MagicMock) triggers clean fallback False
        fallback_loc = MagicMock()
        self.assertFalse(creator_ops.fill_rich_editor_playwright(mock_page, fallback_loc, "Fallback"))

        # Verification failed dict returns False
        fail_loc = MagicMock()
        fail_loc.evaluate.return_value = {"ok": False, "reason": "mismatch"}
        self.assertFalse(creator_ops.fill_rich_editor_playwright(mock_page, fail_loc, "Mismatch"))


if __name__ == "__main__":
    unittest.main()
