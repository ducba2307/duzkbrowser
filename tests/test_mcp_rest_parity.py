"""WP4 tests: PairingCodeStore, REST v2 endpoints, MCP 2026 resources/templates/prompts,
browser_snapshot compact/diff, 6 new MCP tools, and 100% TOOL_REST_PARITY alignment.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch
import urllib.error
import urllib.request

import analytics_core
import api_server
import automation_scheduler
import duzk_mcp_server as mcp
import content_affiliate
import creator_ops
from duzk_engine import aria_snapshot as aria
import manager_core as core
import warmup_presets
import workflow_core


def _http_request(
    url: str,
    *,
    method: str = "GET",
    body: bytes | dict | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], dict | None]:
    req_headers = dict(headers or {})
    data: bytes | None = None
    if isinstance(body, dict):
        data = json.dumps(body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    elif isinstance(body, bytes):
        data = body
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=5) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, dict(resp.headers.items()), json.loads(raw) if raw else None
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8")
        return err.code, dict(err.headers.items()), json.loads(raw) if raw else None


class TestPairingCodeStoreAndRoutes(unittest.TestCase):
    def test_pairing_code_store_ttl_single_use_and_lockout(self) -> None:
        now = [1000.0]
        store = api_server.PairingCodeStore(
            ttl_seconds=120.0,
            max_attempts=5,
            lockout_seconds=300.0,
            time_fn=lambda: now[0],
        )

        issued = store.generate()
        pin = issued["code"]
        self.assertEqual(len(pin), 6)
        self.assertTrue(pin.isdigit())
        self.assertEqual(issued["expires_in"], 120)

        # Single-use consume succeeds then fails on replay
        ok_res = store.consume(pin)
        self.assertTrue(ok_res["ok"])
        replay_res = store.consume(pin)
        self.assertFalse(replay_res["ok"])
        self.assertEqual(replay_res["status_code"], 401)

        # Expiration after 120s
        issued2 = store.generate()
        now[0] += 121.0
        exp_res = store.consume(issued2["code"])
        self.assertFalse(exp_res["ok"])
        self.assertEqual(exp_res["status_code"], 401)
        self.assertTrue(exp_res.get("expired"))

        # 5 failed attempts trigger lockout; 6th attempt (even with valid PIN) gets 429
        issued3 = store.generate()
        bad_pin = "000000" if issued3["code"] != "000000" else "999999"
        for i in range(5):
            r = store.consume(bad_pin)
            self.assertFalse(r["ok"])
            self.assertEqual(r["status_code"], 401)
            self.assertEqual(r["attempts_remaining"], 4 - i)
        locked_res = store.consume(issued3["code"])
        self.assertFalse(locked_res["ok"])
        self.assertEqual(locked_res["status_code"], 429)
        self.assertTrue(locked_res["locked"])

        # Advancing past lockout clears lock
        now[0] += 301.0
        issued4 = store.generate()
        self.assertTrue(store.consume(issued4["code"])["ok"])

    def test_pairing_http_routes_auth_loopback_origin_and_lockout(self) -> None:
        srv = api_server.LocalAPIServer(
            host=api_server.DEFAULT_HOST,
            port=0,
            auth_token="hub-secret-token",
        )
        srv.start()
        try:
            base = srv.base_url
            auth_hdr = {"Authorization": "Bearer hub-secret-token"}

            # pair-code requires Bearer auth
            st_unauth, _, _ = _http_request(f"{base}/api/v2/affiliate/pair-code", method="POST", body={})
            self.assertEqual(st_unauth, 401)

            st_gen, _, gen_data = _http_request(
                f"{base}/api/v2/affiliate/pair-code",
                method="POST",
                body={},
                headers=auth_hdr,
            )
            self.assertEqual(st_gen, 200)
            pin = gen_data["code"]
            self.assertEqual(len(pin), 6)
            self.assertEqual(gen_data["expires_in"], 120)

            # Disallowed Origin rejected with 403 BEFORE pairing exemption
            st_evil, _, _ = _http_request(
                f"{base}/api/v2/affiliate/pair",
                method="POST",
                body={"pin": pin},
                headers={"Origin": "https://evil.example"},
            )
            self.assertEqual(st_evil, 403)

            # Non-loopback client rejected with 403
            with patch.object(api_server, "_is_loopback_client", return_value=False):
                st_remote, _, _ = _http_request(
                    f"{base}/api/v2/affiliate/pair",
                    method="POST",
                    body={"pin": pin},
                )
            self.assertEqual(st_remote, 403)

            # Loopback unauth POST /api/v2/affiliate/pair succeeds once
            st_ok, _, pair_data = _http_request(
                f"{base}/api/v2/affiliate/pair",
                method="POST",
                body={"pin": pin},
            )
            self.assertEqual(st_ok, 200)
            self.assertEqual(
                pair_data,
                {"ok": True, "hubUrl": base, "extensionToken": api_server.clipper_token("hub-secret-token")},
            )

            # Replay rejected with 401
            st_replay, _, _ = _http_request(
                f"{base}/api/v2/affiliate/pair",
                method="POST",
                body={"pin": pin},
            )
            self.assertEqual(st_replay, 401)

            # Brute-force 5 bad PINs -> 429 on 6th
            st_gen2, _, gen2 = _http_request(
                f"{base}/api/v2/affiliate/pair-code",
                method="POST",
                body={},
                headers=auth_hdr,
            )
            self.assertEqual(st_gen2, 200)
            wrong = "111111" if gen2["code"] != "111111" else "222222"
            for _ in range(5):
                st_bad, _, _ = _http_request(
                    f"{base}/api/v2/affiliate/pair",
                    method="POST",
                    body={"pin": wrong},
                )
                self.assertEqual(st_bad, 401)
            st_locked, hdr_locked, d_locked = _http_request(
                f"{base}/api/v2/affiliate/pair",
                method="POST",
                body={"pin": gen2["code"]},
            )
            self.assertEqual(st_locked, 429)
            self.assertTrue(d_locked["locked"])
            self.assertIn("Retry-After", hdr_locked)
        finally:
            srv.stop()


class TestRestV2NewEndpoints(unittest.TestCase):
    def test_all_new_v2_routes_and_unconfigured_501(self) -> None:
        bare = api_server.LocalAPIServer(host=api_server.DEFAULT_HOST, port=0, auth_token="tok")
        bare.start()
        try:
            hdrs = {"Authorization": "Bearer tok"}
            for method, path in (
                ("GET", "/api/v2/affiliate/links"),
                ("POST", "/api/v2/contents"),
                ("GET", "/api/v2/analytics/insights"),
                ("GET", "/api/v2/campaigns/c1/plan"),
                ("POST", "/api/v2/cookie-robot/run"),
                ("DELETE", "/api/v2/schedules/s1"),
                ("POST", "/api/v2/profiles/p1/publish"),
                ("POST", "/api/v2/profiles/p1/health"),
            ):
                st, _, _ = _http_request(f"{bare.base_url}{path}", method=method, body={} if method == "POST" else None, headers=hdrs)
                self.assertEqual(st, 501, f"Expected 501 for {method} {path}")
        finally:
            bare.stop()

        observed: list[tuple[str, object]] = []
        srv = api_server.LocalAPIServer(
            host=api_server.DEFAULT_HOST,
            port=0,
            auth_token="tok-v2",
            on_list_affiliate_links=lambda q: {"ok": True, "links": [{"id": "l1", "network": q.get("network", "")}]},
            on_upsert_affiliate_link=lambda body: {"ok": True, "link": {"id": "l2", **body}},
            on_list_contents=lambda q: [{"id": "ct1", "platform": q.get("platform", "TikTok")}],
            on_upsert_content=lambda body: {"ok": True, "content": {"id": "ct2", **body}},
            on_analytics_collect=lambda body: {"ok": True, "collected": len(body.get("profile_ids", []))},
            on_analytics_insights=lambda q: {"ok": True, "totals": {"followers": 5000}, "alerts": []},
            on_plan_campaign=lambda cid: {"ok": True, "campaign_id": cid, "planned_count": 3},
            on_run_campaign=lambda cid, body: {"ok": True, "campaign_id": cid, "auto_submit": bool(body.get("auto_submit"))},
            on_run_cookie_robot=lambda body: {"ok": True, "preset_id": body.get("preset_id"), "succeeded": 2},
            on_list_schedules=lambda q: [{"id": "s1", "target_type": q.get("target_type", "cookie_robot")}],
            on_upsert_schedule=lambda body: {"ok": True, "schedule": {"id": "s2", **body}},
            on_delete_schedule=lambda sid: sid == "s1",
            on_run_schedule=lambda sid, body: observed.append(("run_sched", (sid, body))) or {"ok": True, "schedule_id": sid},
            on_publish_profile=lambda pid, body: {"ok": True, "platform": body.get("platform"), "caption": "hello"},
            on_check_health=lambda pid, body: {"ok": True, "status": "Live", "platform": body.get("platform", "Facebook")},
        )
        srv.start()
        try:
            hdrs = {"Authorization": "Bearer tok-v2"}
            base = srv.base_url

            s, _, d = _http_request(f"{base}/api/v2/affiliate/links?network=Shopee", headers=hdrs)
            self.assertEqual((s, d["links"][0]["network"]), (200, "Shopee"))

            s, _, d = _http_request(f"{base}/api/v2/affiliate/links", method="POST", body={"name": "Deal"}, headers=hdrs)
            self.assertEqual((s, d["link"]["id"]), (201, "l2"))

            s, _, d = _http_request(f"{base}/api/v2/contents?platform=YouTube", headers=hdrs)
            self.assertEqual((s, d["count"], d["contents"][0]["platform"]), (200, 1, "YouTube"))

            s, _, d = _http_request(f"{base}/api/v2/contents", method="POST", body={"title": "Hook"}, headers=hdrs)
            self.assertEqual((s, d["content"]["id"]), (201, "ct2"))

            s, _, d = _http_request(f"{base}/api/v2/analytics/collect", method="POST", body={"profile_ids": ["p1", "p2"]}, headers=hdrs)
            self.assertEqual((s, d["collected"]), (200, 2))

            s, _, d = _http_request(f"{base}/api/v2/analytics/insights", headers=hdrs)
            self.assertEqual((s, d["totals"]["followers"]), (200, 5000))

            s, _, d = _http_request(f"{base}/api/v2/campaigns/camp-9/plan", headers=hdrs)
            self.assertEqual((s, d["campaign_id"], d["planned_count"]), (200, "camp-9", 3))

            s, _, d = _http_request(f"{base}/api/v2/campaigns/camp-9/run", method="POST", body={"auto_submit": True}, headers=hdrs)
            self.assertEqual((s, d["auto_submit"]), (200, True))

            s, _, d = _http_request(f"{base}/api/v2/cookie-robot/run", method="POST", body={"preset_id": "preset-cookie-robot-vn"}, headers=hdrs)
            self.assertEqual((s, d["succeeded"]), (200, 2))

            s, _, d = _http_request(f"{base}/api/v2/schedules?target_type=workflow", headers=hdrs)
            self.assertEqual((s, d["count"], d["schedules"][0]["target_type"]), (200, 1, "workflow"))

            s, _, d = _http_request(f"{base}/api/v2/schedules", method="POST", body={"name": "Daily"}, headers=hdrs)
            self.assertEqual((s, d["schedule"]["id"]), (201, "s2"))

            s, _, d = _http_request(f"{base}/api/v2/schedules/s1/run", method="POST", body={"force": True}, headers=hdrs)
            self.assertEqual((s, d["schedule_id"]), (200, "s1"))
            self.assertEqual(observed[-1], ("run_sched", ("s1", {"force": True})))

            s_del, _, d_del = _http_request(f"{base}/api/v2/schedules/s1", method="DELETE", headers=hdrs)
            self.assertEqual((s_del, d_del["removed"]), (200, True))

            s_del_404, _, _ = _http_request(f"{base}/api/v2/schedules/missing", method="DELETE", headers=hdrs)
            self.assertEqual(s_del_404, 404)

            s, _, d = _http_request(f"{base}/api/v2/profiles/p1/publish", method="POST", body={"platform": "TikTok Studio"}, headers=hdrs)
            self.assertEqual((s, d["profile_id"], d["platform"]), (200, "p1", "TikTok Studio"))

            s, _, d = _http_request(f"{base}/api/v2/profiles/p1/health", method="POST", body={"platform": "TikTok"}, headers=hdrs)
            self.assertEqual((s, d["status"], d["profile_id"]), (200, "Live", "p1"))
        finally:
            srv.stop()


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

    def evaluate(self, script: str, arg=None):
        return {"ok": True}

    def on(self, evt: str, fn) -> None:
        self.listeners.setdefault(evt, []).append(fn)

    def remove_listener(self, evt: str, fn) -> None:
        if evt in self.listeners and fn in self.listeners[evt]:
            self.listeners[evt].remove(fn)

    def wait_for_timeout(self, _ms: int) -> None:
        return None


class TestMcp2026ResourcesPromptsSnapshotAndTools(unittest.TestCase):
    def _make_backend(self, root: Path) -> mcp.HybridBackend:
        backend = mcp.HybridBackend(
            api_config_loader=lambda: {"port": 59990, "token": "none"},
            profile_store_factory=lambda: core.ProfileStore(root / "profiles.json"),
            proxy_store_factory=lambda: core.ProxyStore(root / "proxies.json"),
            data_root=root,
        )
        backend.gui_api_available = lambda: False  # type: ignore[method-assign]
        return backend

    def test_resources_templates_and_five_prompts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backend = self._make_backend(root)
            prof = backend.create_profile({"name": "Shopee Creator", "platform": "TikTok", "account_username": "@shop_vn"})["profile"]
            pid = prof["id"]

            backend.content_library(action="create", item={"title": "Review SP1", "platform": "TikTok", "caption_template": "Hot deal"})
            backend.affiliate_links(action="create", item={"name": "Noi Chien", "network": "Shopee", "base_url": "https://shope.ee/abc"})
            camp = backend.manage_campaigns(
                action="upsert",
                campaign={
                    "name": "Camp Parity",
                    "platform": "TikTok",
                    "profile_ids": [pid],
                    "target_urls": ["https://tiktok.com/@x/video/1"],
                    "caption_template": "Check {{affiliate_url}}",
                },
            )["campaign"]
            mstore = analytics_core.ChannelMetricsStore(root / "channel_metrics.json")
            mstore.record_snapshot(profile_id=pid, profile_name="Shopee Creator", platform="TikTok", followers=2000, views=40000, likes=3000)

            srv = mcp.McpStdioServer(backend=backend)
            init_r = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2026-07-28"}})
            self.assertEqual(init_r["result"]["capabilities"]["resources"], {"subscribe": False, "listChanged": False})

            res_list = srv.handle_message({"jsonrpc": "2.0", "id": 2, "method": "resources/list"})["result"]["resources"]
            uris = {r["uri"] for r in res_list}
            self.assertEqual(
                uris,
                {
                    "duzk://profiles",
                    "duzk://agent-guide",
                    "duzk://analytics/summary",
                    "duzk://campaigns",
                    "duzk://content-library",
                    "duzk://affiliate-links",
                    "duzk://workflows",
                },
            )

            tpl_list = srv.handle_message({"jsonrpc": "2.0", "id": 3, "method": "resources/templates/list"})["result"]["resourceTemplates"]
            tpl_uris = {t["uriTemplate"] for t in tpl_list}
            self.assertEqual(
                tpl_uris,
                {"duzk://profile/{id}", "duzk://analytics/{profile_id}", "duzk://campaigns/{id}"},
            )

            for static_uri in (
                "duzk://analytics/summary",
                "duzk://campaigns",
                "duzk://content-library",
                "duzk://affiliate-links",
                "duzk://workflows",
            ):
                rr = srv.handle_message({"jsonrpc": "2.0", "id": 10, "method": "resources/read", "params": {"uri": static_uri}})
                self.assertIn("result", rr, f"Failed reading {static_uri}: {rr}")
                parsed = json.loads(rr["result"]["contents"][0]["text"])
                self.assertTrue(parsed["ok"])

            r_prof = json.loads(srv.handle_message({"jsonrpc": "2.0", "id": 11, "method": "resources/read", "params": {"uri": f"duzk://profile/{pid}"}})["result"]["contents"][0]["text"])
            self.assertEqual(r_prof["profile"]["name"], "Shopee Creator")

            r_ana = json.loads(srv.handle_message({"jsonrpc": "2.0", "id": 12, "method": "resources/read", "params": {"uri": f"duzk://analytics/{pid}"}})["result"]["contents"][0]["text"])
            self.assertEqual(r_ana["summary"]["count"], 1)
            self.assertEqual(r_ana["history"]["count"], 1)

            r_camp = json.loads(srv.handle_message({"jsonrpc": "2.0", "id": 13, "method": "resources/read", "params": {"uri": f"duzk://campaigns/{camp['id']}"}})["result"]["contents"][0]["text"])
            self.assertEqual(r_camp["campaign"]["name"], "Camp Parity")
            self.assertEqual(r_camp["plan"]["planned_count"], 1)

            # 5 Prompts
            plist = srv.handle_message({"jsonrpc": "2.0", "id": 20, "method": "prompts/list"})["result"]["prompts"]
            pnames = {p["name"] for p in plist}
            self.assertEqual(
                pnames,
                {
                    "open-account-profile",
                    "daily-creator-warmup",
                    "affiliate-product-to-post",
                    "seeding-campaign-launch",
                    "multi-channel-kpi-audit",
                },
            )
            for pname in pnames:
                pget = srv.handle_message(
                    {
                        "jsonrpc": "2.0",
                        "id": 21,
                        "method": "prompts/get",
                        "params": {"name": pname, "arguments": {"account": "demo", "profile": pid, "campaign_id": camp["id"], "platform": "TikTok"}},
                    }
                )
                self.assertIn("result", pget)
                self.assertTrue(pget["result"]["messages"][0]["content"]["text"])

    def test_snapshot_modes_and_highlight_refs(self) -> None:
        ctrl = mcp.CdpPageController()
        fake_page = MagicMock()
        fake_page.url = "https://studio.example.com"
        fake_page.title.return_value = "Studio"
        fake_page.evaluate.return_value = {
            "url": "https://studio.example.com",
            "title": "Studio",
            "visible_text": "Studio hello world",
            "text_length": 18,
            "links": [],
            "interactive": [],
        }
        aria_states = [
            "- document:\n  - main:\n    - heading \"Studio\" [level=1]\n    - generic:\n      - text: noisy decorative boilerplate\n    - button \"Publish\"",
            "- document:\n  - main:\n    - heading \"Studio\" [level=1]\n    - generic:\n      - text: noisy decorative boilerplate\n    - button \"Publish\"",
            "- document:\n  - main:\n    - heading \"Studio\" [level=1]\n    - generic:\n      - text: noisy decorative boilerplate\n    - button \"Published!\"\n    - link \"View Stats\"",
        ]
        fake_root = MagicMock()
        fake_root.aria_snapshot.side_effect = aria_states
        fake_page.locator.return_value = fake_root

        @contextmanager
        def _fake_cdp(port, ws):
            yield MagicMock()

        ctrl._cdp_browser = _fake_cdp  # type: ignore[method-assign]
        ctrl._pick_page = lambda browser, tab_index=None: (fake_page, [fake_page])  # type: ignore[method-assign]

        # 1. Compact mode strips boilerplate & keeps heading + [e1]
        with patch.object(aria, "highlight_aria_refs", return_value={"ok": True, "highlighted": 1, "skipped": 0, "total": 1, "refs": ["e1"]}) as mock_hl:
            snap_compact = ctrl.snapshot(debug_port=9222, ws_endpoint=None, mode="compact", highlight_refs=True)
        self.assertEqual(snap_compact["mode"], "compact")
        self.assertNotIn("noisy decorative boilerplate", snap_compact["aria_snapshot"])
        self.assertIn('[e1]', snap_compact["aria_snapshot"])
        self.assertEqual(snap_compact["highlight_result"]["highlighted"], 1)
        mock_hl.assert_called_once()

        # 2. Diff mode unchanged on identical state
        snap_diff_same = ctrl.snapshot(debug_port=9222, ws_endpoint=None, mode="diff")
        self.assertEqual(snap_diff_same["mode"], "diff")
        self.assertTrue(snap_diff_same["unchanged"])
        self.assertEqual(snap_diff_same["diff"], "")

        # 3. Diff mode reports added/removed on changed state
        snap_diff_changed = ctrl.snapshot(debug_port=9222, ws_endpoint=None, mode="diff")
        self.assertFalse(snap_diff_changed["unchanged"])
        self.assertTrue(any("Published!" in line for line in snap_diff_changed["added"]))
        self.assertTrue(any("Publish" in line for line in snap_diff_changed["removed"]))

        # 4. Dedicated highlight_refs clear=False and clear=True
        with patch.object(aria, "highlight_aria_refs", return_value={"ok": True, "highlighted": 2, "skipped": 0, "total": 2, "refs": ["e1", "e2"]}):
            hl_res = ctrl.highlight_refs(debug_port=9222, ws_endpoint=None, refresh_snapshot=False)
            self.assertEqual(hl_res["highlighted"], 2)
        with patch.object(aria, "clear_aria_highlights", return_value=True):
            clr_res = ctrl.highlight_refs(debug_port=9222, ws_endpoint=None, clear=True)
            self.assertTrue(clr_res["cleared"])

    def test_six_new_mcp_tools_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backend = self._make_backend(root)
            prof = backend.create_profile({"name": "Worker 01", "platform": "TikTok", "account_status": "Live"})["profile"]
            pid = prof["id"]
            srv = mcp.McpStdioServer(backend=backend)
            tool_map = {t["name"]: t for t in srv._tools}

            for new_tool in (
                "browser_highlight_refs",
                "browser_record_actions",
                "run_cookie_robot",
                "manage_schedules",
                "get_channel_insights",
                "install_mcp_config",
            ):
                self.assertIn(new_tool, tool_map)
                self.assertIn("outputSchema", tool_map[new_tool])

            # 1) browser_highlight_refs
            with patch.object(backend, "_running_cdp_endpoint", return_value=(pid, 9222, None)), patch.object(
                backend.cdp, "highlight_refs", return_value={"ok": True, "highlighted": 3, "skipped": 0, "total": 3, "refs": ["e1", "e2", "e3"], "cleared": False}
            ):
                r1 = srv._call_tool("browser_highlight_refs", {"profile": pid})
                self.assertFalse(r1["isError"])
                self.assertEqual(r1["structuredContent"]["highlighted"], 3)

            # 2) browser_record_actions (LiveCdpActionRecorder start -> events -> status -> to_workflow(save) -> stop)
            fake_page = _FakeRecorderPage()

            @contextmanager
            def _rec_cdp(port, ws):
                yield MagicMock()

            backend.cdp._cdp_browser = _rec_cdp  # type: ignore[method-assign]
            backend.cdp._pick_page = lambda browser, tab_index=None: (fake_page, [fake_page])  # type: ignore[method-assign]
            with patch.object(backend, "_running_cdp_endpoint", return_value=(pid, 9222, None)):
                r_start = srv._call_tool("browser_record_actions", {"profile": pid, "action": "start", "name": "rec1"})
                self.assertFalse(r_start["isError"])
                self.assertTrue(r_start["structuredContent"]["recording"])

                fake_page.bindings["__duzkRecordAction"]({"page": fake_page}, {"action": "click", "selector": "#login-btn"})
                fake_page.bindings["__duzkRecordAction"]({"page": fake_page}, {"action": "input", "selector": "#pwd", "text": "s3cr3t", "field_type": "password"})

                r_stat = srv._call_tool("browser_record_actions", {"profile": pid, "action": "status"})
                self.assertEqual(r_stat["structuredContent"]["events_count"], 2)

                r_wf = srv._call_tool("browser_record_actions", {"profile": pid, "action": "to_workflow", "name": "Saved Login", "save_workflow": True})
                self.assertEqual(r_wf["structuredContent"]["steps_count"], 2)
                self.assertEqual(r_wf["structuredContent"]["steps"][1]["text"], "{{password}}")
                wf_store = workflow_core.WorkflowStore(root / "workflows.json")
                self.assertEqual(len(wf_store.list()), 1)

                r_stop = srv._call_tool("browser_record_actions", {"profile": pid, "action": "stop"})
                self.assertFalse(r_stop["structuredContent"]["recording"])
                self.assertEqual(r_stop["structuredContent"]["steps_count"], 2)

            # 3) run_cookie_robot (list_presets + run + async_task)
            r_presets = srv._call_tool("run_cookie_robot", {"action": "list_presets"})
            self.assertGreaterEqual(len(r_presets["structuredContent"]["presets"]), 3)
            with patch.object(
                warmup_presets,
                "run_cookie_robot_batch",
                return_value={"ok": 1, "failed": 0, "skipped": 0, "total": 1, "stopped": False, "preset_id": "preset-cookie-robot-vn", "preset_name": "VN", "results": []},
            ):
                r_cr = srv._call_tool("run_cookie_robot", {"profile": pid, "preset_id": "preset-cookie-robot-vn"})
                self.assertTrue(r_cr["structuredContent"]["ok"])
                self.assertEqual(r_cr["structuredContent"]["succeeded"], 1)

            # 4) manage_schedules (upsert, list, run_one, run_due, delete)
            r_sup = srv._call_tool(
                "manage_schedules",
                {
                    "action": "upsert",
                    "schedule": {
                        "name": "Morning Cookie",
                        "trigger_type": "interval_minutes",
                        "interval_minutes": 60,
                        "target_type": "cookie_robot",
                        "target_id": "preset-cookie-robot-vn",
                        "profile_ids": [pid],
                    },
                },
            )
            sid = r_sup["structuredContent"]["schedule"]["id"]
            self.assertEqual(srv._call_tool("manage_schedules", {"action": "list"})["structuredContent"]["count"], 1)

            with patch.object(
                creator_ops,
                "run_scheduled_target",
                return_value={"ok": True, "target_type": "cookie_robot", "summary": "Cookie Robot: 1/1 OK", "result": {"ok": 1, "failed": 0, "total": 1}},
            ):
                r_one = srv._call_tool("manage_schedules", {"action": "run_one", "schedule_id": sid})
                self.assertTrue(r_one["structuredContent"]["ok"])
                r_due = srv._call_tool(
                    "manage_schedules",
                    {"action": "run_due", "now_iso": datetime(2030, 1, 1, 12, 0).isoformat()},
                )
                self.assertEqual(r_due["structuredContent"]["ran_count"], 1)

            r_sdel = srv._call_tool("manage_schedules", {"action": "delete", "schedule_id": sid})
            self.assertTrue(r_sdel["structuredContent"]["removed"])

            # 5) get_channel_insights (with collect_batch=True)
            def _fake_batch_collect(targets, *, store=None, **kwargs):
                snap = store.record_snapshot(
                    profile_id=pid,
                    profile_name="Worker 01",
                    platform="TikTok",
                    followers=1500,
                    views=25000,
                    likes=2500,
                    videos=10,
                )
                return {"ok": True, "total": len(targets), "ok_count": len(targets), "failed_count": 0, "skipped_count": 0, "snapshots": [snap]}

            with patch.object(backend, "_running_cdp_endpoint", return_value=(pid, 9222, None)), patch.object(
                analytics_core, "collect_batch_channel_metrics", side_effect=_fake_batch_collect
            ):
                r_ins = srv._call_tool("get_channel_insights", {"collect_batch": True, "platform": "TikTok"})
                self.assertFalse(r_ins["isError"])
                sc = r_ins["structuredContent"]
                self.assertEqual(sc["totals"]["followers"], 1500)
                self.assertEqual(sc["totals"]["engagement_rate"], 10.0)

            # 6) install_mcp_config
            target_cfg = root / "client_mcp.json"
            r_dry = srv._call_tool(
                "install_mcp_config",
                {"client": "antigravity", "transport": "stdio", "target_path": str(target_cfg), "dry_run": True},
            )
            self.assertTrue(r_dry["structuredContent"]["dry_run"])
            self.assertFalse(target_cfg.exists())

            r_inst = srv._call_tool(
                "install_mcp_config",
                {"client": "antigravity", "transport": "http", "target_path": str(target_cfg)},
            )
            self.assertFalse(r_inst["isError"])
            self.assertTrue(target_cfg.is_file())
            written = json.loads(target_cfg.read_text(encoding="utf-8"))
            self.assertIn("duzkbrowser-http", written["mcpServers"])


class TestMcpToolRiskHints(unittest.TestCase):
    def setUp(self) -> None:
        self.hints = {t["name"]: t.get("annotations") for t in mcp.McpStdioServer()._tools}

    def test_every_tool_states_its_risk(self) -> None:
        keys = {"readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"}
        for name, hints in self.hints.items():
            self.assertIsNotNone(hints, name)
            self.assertEqual(set(hints), keys, name)
            self.assertTrue(all(isinstance(v, bool) for v in hints.values()), name)
            self.assertFalse(hints["readOnlyHint"] and hints["destructiveHint"], name)

    def test_tools_that_delete_overwrite_or_publish_are_never_called_safe(self) -> None:
        for name in (
            "delete_profile", "update_profile", "set_cookies", "browser_eval_js", "browser_click_ref",
            "browser_interact", "run_workflow", "run_campaign", "content_library", "affiliate_links",
            "manage_campaigns", "manage_schedules", "clean_profile_caches", "diversify_fingerprints",
            "install_mcp_config",
        ):
            self.assertTrue(self.hints[name]["destructiveHint"], name)

    def test_only_pure_lookups_are_read_only(self) -> None:
        self.assertEqual(
            {name for name, h in self.hints.items() if h["readOnlyHint"]},
            {
                "health_check", "find_profiles", "get_profile_detail", "get_2fa_otp", "list_proxies",
                "get_cookies", "browser_snapshot", "browser_extract_schema", "browser_wait_for_network_idle",
                "list_warmup_presets", "get_async_task",
            },
        )


class TestMcpRestParityAlignment(unittest.TestCase):
    def test_100_percent_tool_rest_parity_with_api_schema(self) -> None:
        tools = {t["name"]: t for t in mcp._tool_definitions()}
        self.assertEqual(len(tools), 53)
        self.assertIn("diversify_fingerprints", tools)

        schema_endpoints = {(ep["method"], ep["path"]) for ep in api_server.build_api_schema()["endpoints"]}
        parity_endpoints: set[tuple[str, str]] = set()
        for tool_name, method, path in mcp.TOOL_REST_PARITY:
            self.assertIn(tool_name, tools, f"Missing MCP tool in TOOL_REST_PARITY: {tool_name}")
            self.assertIn((method, path), schema_endpoints, f"Missing REST schema endpoint: {method} {path}")
            parity_endpoints.add((method, path))

        # Every REST schema endpoint is either in TOOL_REST_PARITY or an explicit alias/meta/extension/transport route
        non_tool_routes = {
            ("GET", "/api/v1/health"),
            ("GET", "/api/v2/schema"),
            ("GET", "/api/v1/profiles"),
            ("GET", "/api/v1/profiles/{id}/status"),
            ("POST", "/api/v1/profiles/{id}/workflow"),
            ("POST", "/api/v2/affiliate/clip"),
            ("POST", "/api/v2/affiliate/pair-code"),
            ("POST", "/api/v2/affiliate/pair"),
            ("POST", "/mcp"),
        }
        uncovered = schema_endpoints - parity_endpoints - non_tool_routes
        self.assertEqual(uncovered, set(), f"REST endpoints missing from TOOL_REST_PARITY: {uncovered}")


if __name__ == "__main__":
    unittest.main()
