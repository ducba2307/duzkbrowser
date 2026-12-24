from __future__ import annotations

import json
import socket
import threading
import unittest
import urllib.error
import urllib.request
from typing import Any

from api_server import APIError, DEFAULT_HOST, DEFAULT_PORT, LocalAPIServer, find_free_port


def _request(
    url: str,
    method: str = "GET",
    body: bytes | dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], dict[str, Any] | None]:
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
            parsed = json.loads(raw) if raw else None
            return resp.status, dict(resp.headers.items()), parsed
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8")
        parsed = json.loads(raw) if raw else None
        return err.code, dict(err.headers.items()), parsed


class TestFindFreePort(unittest.TestCase):
    def test_returns_bindable_ephemeral_port(self) -> None:
        port = find_free_port()
        self.assertIsInstance(port, int)
        self.assertGreater(port, 0)
        self.assertLessEqual(port, 65535)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", port))


class TestLocalAPIServerLifecycle(unittest.TestCase):
    def test_defaults_and_start_stop_idempotency(self) -> None:
        server = LocalAPIServer(port=0)
        self.assertEqual(server.host, DEFAULT_HOST)
        self.assertEqual(server.port, 0)
        self.assertFalse(server.is_running())

        default_server = LocalAPIServer()
        self.assertEqual(default_server.host, DEFAULT_HOST)
        self.assertEqual(default_server.port, DEFAULT_PORT)

        bound_port = server.start()
        try:
            self.assertTrue(server.is_running())
            self.assertGreater(bound_port, 0)
            self.assertEqual(server.port, bound_port)
            # Idempotent start returns same bound port
            self.assertEqual(server.start(), bound_port)

            status, _, data = _request(f"{server.base_url}/api/v1/health")
            self.assertEqual(status, 200)
            self.assertEqual(data, {"ok": True, "version": "1.0"})
        finally:
            server.stop()

        self.assertFalse(server.is_running())
        # Idempotent stop
        server.stop()
        self.assertFalse(server.is_running())


class TestLocalAPIServerEndpoints(unittest.TestCase):
    def setUp(self) -> None:
        self.profiles = [
            {"id": "p1", "name": "Profile 1", "status": "stopped"},
            {"id": "p 2", "name": "Profile 2", "status": "running"},
        ]
        self.started_calls: list[tuple[str, dict[str, Any]]] = []
        self.stopped_calls: list[str] = []

        def on_list() -> list[dict[str, Any]]:
            return list(self.profiles)

        def on_start(profile_id: str, options: dict[str, Any]) -> dict[str, Any]:
            self.started_calls.append((profile_id, options))
            if profile_id == "missing":
                raise KeyError(f"Profile {profile_id} not found")
            if profile_id == "bad":
                raise ValueError("Invalid launch options")
            if profile_id == "busy":
                raise APIError("Profile already running", status_code=409)
            if profile_id == "crash":
                raise RuntimeError("Unexpected failure")
            return {
                "debug_port": 9222,
                "ws_endpoint": "ws://127.0.0.1:9222/devtools/browser/abc-123",
                "pid": 4321,
            }

        def on_stop(profile_id: str) -> dict[str, Any] | bool:
            self.stopped_calls.append(profile_id)
            if profile_id == "not-running":
                return False
            if profile_id == "custom":
                return {"stopped": True, "elapsed_ms": 15}
            return True

        def on_status(profile_id: str) -> dict[str, Any] | None:
            if profile_id == "missing":
                return None
            return {"running": profile_id == "p 2", "debug_port": 9222 if profile_id == "p 2" else None}

        self.server = LocalAPIServer(
            host="127.0.0.1",
            port=0,
            on_list=on_list,
            on_start=on_start,
            on_stop=on_stop,
            on_status=on_status,
        )
        self.server.start()
        self.base = self.server.base_url

    def tearDown(self) -> None:
        self.server.stop()

    def test_health_and_cors(self) -> None:
        status, headers, data = _request(f"{self.base}/api/v1/health")
        self.assertEqual(status, 200)
        self.assertEqual(data, {"ok": True, "version": "1.0"})
        # No wildcard Access-Control-Allow-Origin
        self.assertIsNone(headers.get("Access-Control-Allow-Origin"))

        # Allowed localhost Origin is echoed
        s_local, h_local, _ = _request(
            f"{self.base}/api/v1/health",
            headers={"Origin": "http://localhost:3000"},
        )
        self.assertEqual(s_local, 200)
        self.assertEqual(h_local.get("Access-Control-Allow-Origin"), "http://localhost:3000")

        # Foreign Origin is rejected with 403
        s_evil, h_evil, d_evil = _request(
            f"{self.base}/api/v1/health",
            headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(s_evil, 403)
        self.assertFalse(d_evil["ok"])
        self.assertIsNone(h_evil.get("Access-Control-Allow-Origin"))

        opt_status, opt_headers, opt_data = _request(
            f"{self.base}/api/v1/health",
            method="OPTIONS",
            headers={"Origin": "http://127.0.0.1:8080"},
        )
        self.assertEqual(opt_status, 204)
        self.assertIsNone(opt_data)
        self.assertEqual(opt_headers.get("Access-Control-Allow-Origin"), "http://127.0.0.1:8080")
        self.assertIn("POST", opt_headers.get("Access-Control-Allow-Methods", ""))

    def test_list_profiles(self) -> None:
        status, _, data = _request(f"{self.base}/api/v1/profiles")
        self.assertEqual(status, 200)
        self.assertEqual(data, {"ok": True, "profiles": self.profiles})

    def test_start_profile_with_json_and_query(self) -> None:
        status, _, data = _request(
            f"{self.base}/api/v1/profiles/p1/start?headless=false&win_pos=0,0",
            method="POST",
            body={"headless": True, "args": ["--mute-audio"]},
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            data,
            {
                "ok": True,
                "profile_id": "p1",
                "debug_port": 9222,
                "debug_address": "127.0.0.1:9222",
                "ws_endpoint": "ws://127.0.0.1:9222/devtools/browser/abc-123",
                "pid": 4321,
            },
        )
        self.assertEqual(
            self.started_calls,
            [("p1", {"headless": True, "win_pos": "0,0", "args": ["--mute-audio"]})],
        )

    def test_start_profile_empty_body_and_url_decoding(self) -> None:
        status, _, data = _request(f"{self.base}/api/v1/profiles/p%202/start", method="POST")
        self.assertEqual(status, 200)
        self.assertEqual(data["profile_id"], "p 2")
        self.assertEqual(self.started_calls[-1], ("p 2", {}))

    def test_start_profile_invalid_json(self) -> None:
        status, _, data = _request(
            f"{self.base}/api/v1/profiles/p1/start",
            method="POST",
            body=b"{not-valid-json",
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 400)
        self.assertFalse(data["ok"])
        self.assertIn("Invalid JSON", data["error"])

        status2, _, data2 = _request(
            f"{self.base}/api/v1/profiles/p1/start",
            method="POST",
            body=b'["not", "an", "object"]',
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status2, 400)
        self.assertFalse(data2["ok"])

    def test_start_profile_callback_exceptions(self) -> None:
        s1, _, d1 = _request(f"{self.base}/api/v1/profiles/missing/start", method="POST")
        self.assertEqual(s1, 404)
        self.assertFalse(d1["ok"])

        s2, _, d2 = _request(f"{self.base}/api/v1/profiles/bad/start", method="POST")
        self.assertEqual(s2, 400)
        self.assertFalse(d2["ok"])

        s3, _, d3 = _request(f"{self.base}/api/v1/profiles/busy/start", method="POST")
        self.assertEqual(s3, 409)
        self.assertFalse(d3["ok"])

        s4, _, d4 = _request(f"{self.base}/api/v1/profiles/crash/start", method="POST")
        self.assertEqual(s4, 500)
        self.assertFalse(d4["ok"])

    def test_stop_profile(self) -> None:
        status, _, data = _request(f"{self.base}/api/v1/profiles/p1/stop", method="POST")
        self.assertEqual(status, 200)
        self.assertEqual(data, {"ok": True, "profile_id": "p1"})

        s_false, _, d_false = _request(f"{self.base}/api/v1/profiles/not-running/stop", method="POST")
        self.assertEqual(s_false, 404)
        self.assertFalse(d_false["ok"])

        s_dict, _, d_dict = _request(f"{self.base}/api/v1/profiles/custom/stop", method="POST")
        self.assertEqual(s_dict, 200)
        self.assertEqual(d_dict, {"ok": True, "profile_id": "custom", "stopped": True, "elapsed_ms": 15})

    def test_profile_status(self) -> None:
        s1, _, d1 = _request(f"{self.base}/api/v1/profiles/p%202/status")
        self.assertEqual(s1, 200)
        self.assertEqual(d1, {"ok": True, "profile_id": "p 2", "running": True, "debug_port": 9222})

        s2, _, d2 = _request(f"{self.base}/api/v1/profiles/missing/status")
        self.assertEqual(s2, 404)
        self.assertFalse(d2["ok"])

    def test_not_found_and_method_not_allowed(self) -> None:
        s_404, _, d_404 = _request(f"{self.base}/api/v1/unknown")
        self.assertEqual(s_404, 404)
        self.assertFalse(d_404["ok"])

        for path, wrong_method in [
            ("/api/v1/health", "POST"),
            ("/api/v1/profiles", "POST"),
            ("/api/v1/profiles/p1/start", "GET"),
            ("/api/v1/profiles/p1/stop", "GET"),
            ("/api/v1/profiles/p1/status", "POST"),
        ]:
            status, _, data = _request(f"{self.base}{path}", method=wrong_method)
            self.assertEqual(status, 405, f"Expected 405 for {wrong_method} {path}")
            self.assertFalse(data["ok"])

    def test_concurrent_requests(self) -> None:
        results: list[int] = []
        lock = threading.Lock()

        def worker(idx: int) -> None:
            code, _, payload = _request(f"{self.base}/api/v1/profiles/p{idx}/start", method="POST")
            self.assertEqual(code, 200)
            self.assertTrue(payload["ok"])
            with lock:
                results.append(idx)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)

        self.assertEqual(sorted(results), list(range(10)))


class TestUnconfiguredCallbacks(unittest.TestCase):
    def setUp(self) -> None:
        self.server = LocalAPIServer(port=0)
        self.server.start()
        self.base = self.server.base_url

    def tearDown(self) -> None:
        self.server.stop()

    def test_unconfigured_callbacks_behavior(self) -> None:
        s_list, _, d_list = _request(f"{self.base}/api/v1/profiles")
        self.assertEqual(s_list, 200)
        self.assertEqual(d_list, {"ok": True, "profiles": []})

        for path, method in [
            ("/api/v1/profiles/p1/start", "POST"),
            ("/api/v1/profiles/p1/stop", "POST"),
            ("/api/v1/profiles/p1/status", "GET"),
        ]:
            status, _, data = _request(f"{self.base}{path}", method=method)
            self.assertEqual(status, 501)
            self.assertFalse(data["ok"])


class TestLocalAPIServerSecurityAndV2(unittest.TestCase):
    def setUp(self) -> None:
        self.token = "secret-test-token-123"
        self.workflow_calls: list[tuple[str, dict[str, Any]]] = []
        self.cookies_store: dict[str, list[dict[str, Any]]] = {
            "p1": [{"name": "sid", "value": "abc", "domain": ".example.com", "path": "/"}]
        }

        def on_workflow(profile_id: str, payload: dict[str, Any]) -> dict[str, Any]:
            self.workflow_calls.append((profile_id, payload))
            return {"queued_steps": len(payload.get("steps", []))}

        def on_export_cookies(profile_id: str) -> list[dict[str, Any]]:
            return list(self.cookies_store.get(profile_id, []))

        def on_import_cookies(profile_id: str, payload: dict[str, Any]) -> dict[str, Any]:
            items = payload.get("cookies", [])
            self.cookies_store.setdefault(profile_id, []).extend(items)
            return {"imported": len(items), "skipped": 0}

        self.server = LocalAPIServer(
            host="127.0.0.1",
            port=0,
            on_list=lambda: [{"id": "p1"}],
            on_workflow=on_workflow,
            on_export_cookies=on_export_cookies,
            on_import_cookies=on_import_cookies,
            auth_token=self.token,
        )
        self.server.start()
        self.base = self.server.base_url

    def tearDown(self) -> None:
        self.server.stop()

    def test_bearer_auth_and_token_rotation(self) -> None:
        s_no_auth, _, d_no_auth = _request(f"{self.base}/api/v1/profiles")
        self.assertEqual(s_no_auth, 401)
        self.assertFalse(d_no_auth["ok"])

        s_bad, _, _ = _request(
            f"{self.base}/api/v1/profiles",
            headers={"Authorization": "Bearer wrong-token"},
        )
        self.assertEqual(s_bad, 401)

        s_ok, _, d_ok = _request(
            f"{self.base}/api/v1/profiles",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(s_ok, 200)
        self.assertTrue(d_ok["ok"])

        self.server.set_auth_token("rotated-token-456")
        s_old, _, _ = _request(
            f"{self.base}/api/v1/profiles",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(s_old, 401)
        s_new, _, _ = _request(
            f"{self.base}/api/v1/profiles",
            headers={"Authorization": "Bearer rotated-token-456"},
        )
        self.assertEqual(s_new, 200)

    def test_v2_workflow_and_cookies_endpoints(self) -> None:
        auth = {"Authorization": f"Bearer {self.token}"}
        s_wf, _, d_wf = _request(
            f"{self.base}/api/v1/profiles/p1/workflow",
            method="POST",
            body={"steps": [{"action": "goto", "url": "https://example.com"}]},
            headers=auth,
        )
        self.assertEqual(s_wf, 200)
        self.assertEqual(d_wf["queued_steps"], 1)

        s_exp, _, d_exp = _request(f"{self.base}/api/v1/profiles/p1/cookies", headers=auth)
        self.assertEqual(s_exp, 200)
        self.assertEqual(d_exp["count"], 1)
        self.assertEqual(d_exp["cookies"][0]["name"], "sid")

        s_imp, _, d_imp = _request(
            f"{self.base}/api/v1/profiles/p1/cookies",
            method="POST",
            body={"cookies": [{"name": "tok", "value": "xyz", "domain": ".example.com"}]},
            headers=auth,
        )
        self.assertEqual(s_imp, 200)
        self.assertEqual(d_imp["imported"], 1)


class TestAPIV2Endpoints(unittest.TestCase):
    def setUp(self) -> None:
        self.token = "v2-secret-token"
        self.profiles = [
            {
                "id": "p1",
                "name": "Alpha FB",
                "group": "Social",
                "platform": "Facebook",
                "status": "running",
                "detected_summary": "FB: Minh Anh (100012345)",
                "detected_searchable": "minh anh 100012345",
            },
            {
                "id": "p2",
                "name": "Beta TikTok",
                "group": "Commerce",
                "platform": "TikTok",
                "status": "stopped",
                "detected_summary": "TT: @shop_99",
                "detected_searchable": "@shop_99",
            },
        ]
        self.proxies = [{"id": "px1", "name": "US Proxy", "proxy_server": "http://1.2.3.4:8080"}]

        def on_list():
            return list(self.profiles)

        def on_get(pid: str):
            p = next((x for x in self.profiles if x["id"] == pid), None)
            return {"ok": True, "profile": p} if p else None

        def on_create(body: dict):
            item = {"id": "p3", "name": body["name"], "platform": body.get("platform", "Khác"), "status": "stopped"}
            self.profiles.append(item)
            return {"ok": True, "profile": item}

        def on_update(pid: str, body: dict):
            p = next((x for x in self.profiles if x["id"] == pid), None)
            if not p:
                return {"ok": False, "status_code": 404, "error": "not found"}
            p.update(body)
            return {"ok": True, "profile": p}

        def on_delete(pid: str, perm: bool):
            self.profiles = [x for x in self.profiles if x["id"] != pid]
            return {"ok": True, "profile_id": pid, "permanent": perm}

        def on_clone(pid: str):
            return {"ok": True, "profile": {"id": "p4", "name": f"{pid}-clone"}}

        self.server = LocalAPIServer(
            host=DEFAULT_HOST,
            port=0,
            auth_token=self.token,
            on_list=on_list,
            on_get_profile=on_get,
            on_create_profile=on_create,
            on_update_profile=on_update,
            on_delete_profile=on_delete,
            on_clone_profile=on_clone,
            on_scan_accounts=lambda body: {"ok": True, "scanned": 2, "with_accounts": 2, "errors": []},
            on_get_otp=lambda pid: {"ok": True, "otp": "123456", "seconds_remaining": 18},
            on_list_proxies=lambda: list(self.proxies),
            on_create_proxy=lambda body: {"ok": True, "proxy": {"id": "px2", **body}},
            on_test_proxy=lambda pxid: {"ok": True, "proxy_id": pxid, "health": {"ok": True, "ip": "1.2.3.4"}},
            on_workflow_sync=lambda pid, body: {"ok": True, "completed": len(body.get("steps", [])), "total": len(body.get("steps", [])), "logs": ["ok"]},
            on_health_details=lambda: {"app_version": "6.1.0", "total_profiles": len(self.profiles)},
        )
        self.server.start()
        self.base = self.server.base_url
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def tearDown(self) -> None:
        self.server.stop()

    def test_v2_health_schema_and_filtering(self) -> None:
        s, _, h = _request(f"{self.base}/api/v2/health", headers=self.headers)
        self.assertEqual(s, 200)
        self.assertEqual(h["version"], "2.0")
        self.assertEqual(h["total_profiles"], 2)

        s, _, sch = _request(f"{self.base}/api/v2/schema", headers=self.headers)
        self.assertEqual(s, 200)
        paths = {ep["path"] for ep in sch["endpoints"]}
        self.assertIn("/api/v2/profiles/{id}/workflow-sync", paths)

        s, _, flt = _request(f"{self.base}/api/v2/profiles?account=@shop_99", headers=self.headers)
        self.assertEqual(s, 200)
        self.assertEqual(len(flt["profiles"]), 1)
        self.assertEqual(flt["profiles"][0]["id"], "p2")

    def test_v2_crud_otp_proxies_and_sync_workflow(self) -> None:
        s, _, c = _request(f"{self.base}/api/v2/profiles", method="POST", body={"name": "Gamma"}, headers=self.headers)
        self.assertEqual(s, 201)
        self.assertEqual(c["profile"]["id"], "p3")

        s, _, g = _request(f"{self.base}/api/v2/profiles/p3", headers=self.headers)
        self.assertEqual(s, 200)
        self.assertEqual(g["profile"]["name"], "Gamma")

        s, _, u = _request(f"{self.base}/api/v2/profiles/p3", method="PATCH", body={"notes": "ready"}, headers=self.headers)
        self.assertEqual(s, 200)
        self.assertEqual(u["profile"]["notes"], "ready")

        s, _, cl = _request(f"{self.base}/api/v2/profiles/p3/clone", method="POST", body={}, headers=self.headers)
        self.assertEqual(s, 201)
        self.assertEqual(cl["profile"]["id"], "p4")

        s, _, otp = _request(f"{self.base}/api/v2/profiles/p1/otp", headers=self.headers)
        self.assertEqual(s, 200)
        self.assertEqual(otp["otp"], "123456")

        s, _, sc = _request(f"{self.base}/api/v2/profiles/scan-accounts", method="POST", body={}, headers=self.headers)
        self.assertEqual(s, 200)
        self.assertEqual(sc["scanned"], 2)

        s, _, wf = _request(
            f"{self.base}/api/v2/profiles/p1/workflow-sync",
            method="POST",
            body={"steps": [{"action": "wait", "seconds": 0}]},
            headers=self.headers,
        )
        self.assertEqual(s, 200)
        self.assertEqual(wf["completed"], 1)

        s, _, px = _request(f"{self.base}/api/v2/proxies", headers=self.headers)
        self.assertEqual(s, 200)
        self.assertEqual(px["count"], 1)

        s, _, pxt = _request(f"{self.base}/api/v2/proxies/px1/test", method="POST", body={}, headers=self.headers)
        self.assertEqual(s, 200)
        self.assertTrue(pxt["health"]["ok"])

        s, _, dl = _request(f"{self.base}/api/v2/profiles/p3?permanent=1", method="DELETE", headers=self.headers)
        self.assertEqual(s, 200)
        self.assertTrue(dl["permanent"])


if __name__ == "__main__":
    unittest.main()
