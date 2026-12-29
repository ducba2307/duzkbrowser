from __future__ import annotations

import http.client
import json
import unittest

import account_vault
import api_server
import manager_core as core

BLOCKED_ID = "almalgbpmcfpdaopimbdchdliminoign"


class TestAccountPatch(unittest.TestCase):
    def test_partial_patch_keeps_stored_credentials(self) -> None:
        stored = {"name": "a", "account_password": "cipher", "account_2fa_secret": "cipher2"}
        patch = {"name": "b"}
        account_vault.apply_account_fields(patch, patch, partial=True)
        stored.update(patch)
        self.assertEqual(
            stored, {"name": "b", "account_password": "cipher", "account_2fa_secret": "cipher2"}
        )

    def test_partial_patch_can_still_clear_a_field(self) -> None:
        patch = {"account_password": ""}
        account_vault.apply_account_fields(patch, patch, partial=True)
        self.assertEqual(patch, {"account_password": ""})


class TestLaunchInputs(unittest.TestCase):
    def test_flags_never_reach_the_command_line(self) -> None:
        urls = core.safe_launch_urls(["--no-sandbox", "file:///etc/passwd", "example.com", "about:blank"])
        self.assertFalse([u for u in urls if u.startswith("-") or u.startswith("file:")])
        self.assertIn("https://example.com", urls)
        self.assertIn("about:blank", urls)
        self.assertEqual(core.safe_launch_urls([]), [core.DEFAULT_HOME])

    def test_blocked_extension_matches_both_separators(self) -> None:
        self.assertTrue(core.is_blocked_extension("D:\\app\\extensions\\" + BLOCKED_ID))
        self.assertTrue(core.is_blocked_extension("/app/extensions/" + BLOCKED_ID))
        self.assertFalse(core.is_blocked_extension("/app/extensions/cookies-manager"))


class TestLocalApiGuards(unittest.TestCase):
    def setUp(self) -> None:
        self.server = api_server.LocalAPIServer(port=0, on_list=lambda: [], auth_token="tok")
        self.port = self.server.start()
        self.addCleanup(self.server.stop)

    def _request(self, headers: dict[str, str]) -> tuple[int, str | None]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET", "/api/v1/profiles", headers={"Authorization": "Bearer tok", **headers})
            resp = conn.getresponse()
            json.loads(resp.read())
            return resp.status, resp.getheader("Connection")
        finally:
            conn.close()

    def test_foreign_host_is_rejected_and_connection_closed(self) -> None:
        self.assertEqual(self._request({"Host": "evil.example"}), (403, "close"))

    def test_extension_origin_needs_a_token(self) -> None:
        origin = {"Origin": "chrome-extension://" + "a" * 32}
        limited = f"Bearer {api_server.clipper_token('tok')}"
        self.assertEqual(self._request({**origin, "Authorization": limited})[0], 403)  # known, but not for profiles
        self.assertEqual(self._request(origin)[0], 401)  # the main token is not for extensions
        self.assertEqual(self._request({**origin, "Authorization": "Bearer wrong"})[0], 401)


if __name__ == "__main__":
    unittest.main()
