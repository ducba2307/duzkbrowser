"""Unit tests for standalone DuzkBrowser v7.0 engine, P0 security, API clip, and extension hygiene."""

from __future__ import annotations

import hashlib
import io
import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import api_server
import duzk_mcp_server as mcp
import content_affiliate as ca
import duzk_engine
import manager_core as core
from duzk_engine import engines, geoip, launcher


def _make_zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


class _FakeStreamResp:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def __enter__(self) -> "_FakeStreamResp":
        return self

    def __exit__(self, *args) -> None:
        return None

    def raise_for_status(self) -> None:
        return None

    def iter_bytes(self, chunk_size: int = 65536):
        for i in range(0, len(self._data), chunk_size):
            yield self._data[i : i + chunk_size]


class TestDuzkEngineAdapters(unittest.TestCase):
    def test_zero_cloakbrowser_import_in_runtime_modules(self) -> None:
        self.assertNotIn("cloakbrowser", sys.modules)
        diag = core.system_diagnostics()
        self.assertFalse(diag["license"]["keyed"])
        self.assertEqual(diag["license"]["mode"], "keyless")
        self.assertEqual(diag["app_brand"], "DuzkBrowser")

    def test_version_parsing_and_brand_alignment(self) -> None:
        self.assertEqual(engines.parse_version_tuple("156.0.8078.47.7-pro"), (156, 0, 8078, 47, 7))
        self.assertEqual(engines.extract_major_version("150.0.7871.186"), "150")
        self.assertEqual(
            engines.align_brand_version("Chrome", "146.0.7680.177", "150.0.7871.186"),
            "150.0.7871.186",
        )
        self.assertEqual(
            engines.align_brand_version("Edge", "146.0.3856.62", "150.0.7871.186"),
            "150.0.3856.62",
        )
        self.assertEqual(
            engines.align_brand_version("Opera", "131.0.5920.41", "150.0.7871.186"),
            "131.0.5920.41",
        )

    def test_adapter_detection_and_arg_translation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            legacy_dir = root / "chromium-146.0.7680.177.5"
            legacy_dir.mkdir(parents=True)
            (legacy_dir / "chrome.exe").write_bytes(b"MZ")

            fp_dir = root / "fingerprint-chromium-158.0.8127.107"
            fp_dir.mkdir(parents=True)
            (fp_dir / "chrome.exe").write_bytes(b"MZ")
            (fp_dir / "150.0.7871.186.manifest").write_text("<assembly/>", encoding="utf-8")

            installs = engines.list_installed_engines([root])
            kinds = {item.kind: item for item in installs}
            self.assertIn("chromium_legacy", kinds)
            self.assertIn("fingerprint_chromium", kinds)
            self.assertEqual(kinds["fingerprint_chromium"].core_version, "150.0.7871.186")

            legacy_args = engines.get_adapter("chromium_legacy").build_fingerprint_args(
                12345,
                {"persona": "windows", "device_mode": "desktop", "fp_noise": False, "fp_brand": "Chrome", "fp_brand_version": "146.0.7680.177"},
                binary_version="146.0.7680.177.5",
            )
            self.assertIn("--fingerprint-noise=false", legacy_args)
            self.assertIn("--fingerprint-taskbar-height=48", legacy_args)
            self.assertNotIn("--fingerprint-portable-cookies", legacy_args)

            fp_args = engines.get_adapter("fingerprint_chromium").build_fingerprint_args(
                12345,
                {
                    "persona": "windows",
                    "fp_noise": False,
                    "fp_brand": "Chrome",
                    "fp_brand_version": "146.0.7680.177",
                    "fp_device_memory": "16",
                    "fp_screen_width": "2560",
                    "fp_screen_height": "1440",
                    "fp_dpr": "1.25",
                    "fp_location": "10.77,106.70",
                },
                binary_version=kinds["fingerprint_chromium"].core_version,
            )
            self.assertIn("--disable-spoofing=canvas,audio,clientrects,gpu", fp_args)
            self.assertIn("--fingerprint-brand-version=150.0.7871.186", fp_args)
            self.assertIn("--fingerprint-memory=16", fp_args)
            self.assertIn("--fingerprint-screen-width=2560", fp_args)
            self.assertIn("--fingerprint-screen-height=1440", fp_args)
            self.assertIn("--fingerprint-device-scale-factor=1.25", fp_args)
            self.assertIn("--fingerprint-location=10.77,106.70", fp_args)
            self.assertEqual(
                engines.get_adapter("fingerprint_chromium").build_locale_timezone_args("vi-VN", "Asia/Ho_Chi_Minh"),
                ["--timezone=Asia/Ho_Chi_Minh", "--lang=vi-VN", "--accept-lang=vi-VN"],
            )

    def test_fingerprint_chromium_install_sha256_verification_and_zip_slip_guard(self) -> None:
        adapter = engines.FingerprintChromiumAdapter()
        zip_bytes = _make_zip_bytes({"fingerprint-chromium/chrome.exe": b"PE-OK"})
        good_sha = hashlib.sha256(zip_bytes).hexdigest()

        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            rel_bad = engines.RemoteReleaseInfo(
                kind="fingerprint_chromium",
                version="150.0.7871.186",
                tag_name="150.0.7871.186",
                download_url="https://example.com/fp.zip",
                asset_name="fp.zip",
                sha256="0" * 64,
            )
            with patch("httpx.stream", return_value=_FakeStreamResp(zip_bytes)):
                with self.assertRaises(RuntimeError):
                    adapter.install_release(rel_bad, cache_root=cache, require_sha256=True)
            self.assertFalse((cache / "fingerprint-chromium-150.0.7871.186").exists())

            rel_good = engines.RemoteReleaseInfo(
                kind="fingerprint_chromium",
                version="150.0.7871.186",
                tag_name="150.0.7871.186",
                download_url="https://example.com/fp.zip",
                asset_name="fp.zip",
                sha256=good_sha,
            )
            with patch("httpx.stream", return_value=_FakeStreamResp(zip_bytes)):
                installed = adapter.install_release(rel_good, cache_root=cache, require_sha256=True)
            self.assertTrue(Path(installed.binary_path).is_file())

            # Zip-slip guard
            evil_zip = _make_zip_bytes({"../../evil.exe": b"BAD"})
            rel_evil = engines.RemoteReleaseInfo(
                kind="fingerprint_chromium",
                version="150.0.7871.999",
                tag_name="150.0.7871.999",
                download_url="https://example.com/evil.zip",
                asset_name="evil.zip",
                sha256=hashlib.sha256(evil_zip).hexdigest(),
            )
            with patch("httpx.stream", return_value=_FakeStreamResp(evil_zip)):
                with self.assertRaises(RuntimeError):
                    adapter.install_release(rel_evil, cache_root=cache, require_sha256=True)


class TestSecurityGeoipAndLauncher(unittest.TestCase):
    def test_geoip_cgnat_and_private_filter(self) -> None:
        self.assertTrue(geoip.is_non_global_ip("100.64.0.1"))
        self.assertTrue(geoip.is_non_global_ip("192.168.1.1"))
        self.assertTrue(geoip.is_non_global_ip("127.0.0.1"))
        self.assertTrue(geoip.is_non_global_ip("fc00::1"))
        self.assertFalse(geoip.is_non_global_ip("1.1.1.1"))

    def test_seed_legacy_fallback_proxy_encoding_and_loopback_cdp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "prof"
            pdir.mkdir()
            (pdir / ".cloakbrowser-seed").write_text("42424\n", encoding="ascii")
            args = launcher.persistent_seed_args(pdir, True, [])
            self.assertEqual(args, ["--fingerprint=42424"])

        norm_proxy = launcher.normalize_proxy_url("http://user@name:p=a@ss@proxy.example.com:8080")
        self.assertIn("user%40name:p%3Da%40ss@proxy.example.com:8080", norm_proxy)

        built = launcher.build_args(True, ["--remote-debugging-port=9555", "--no-sandbox"], headless=False)
        self.assertIn("--remote-debugging-address=127.0.0.1", built)

        with patch.object(launcher, "resolve_browser_binary", return_value={
            "installed": True,
            "kind": "chromium_legacy",
            "version": "146.0.7680.177.5",
            "binary_path": __file__,
        }):
            opts = launcher.build_launch_options(headless=True, chromium_sandbox=True, stealth_args=True)
        self.assertNotIn("--no-sandbox", opts["args"])


class TestMcpLockApiClipAndExtensionSafety(unittest.TestCase):
    def test_mcp_standalone_enforces_profile_lock_and_loopback_cdp(self) -> None:
        mgr = mcp.StandaloneBrowserManager()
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
            patch.object(mcp.StandaloneBrowserManager, "_probe_ws_endpoint", return_value="ws://0.0.0.0:9222/devtools/browser/abc"),
            patch.object(mcp.subprocess, "Popen", side_effect=fake_popen),
        ):
            pid = "00000000-0000-0000-0000-000000000011"
            res = mgr.start({"id": pid, "fingerprint_seed": 23456}, debug_port=9222)
            self.assertIn("--remote-debugging-address=127.0.0.1", captured_cmd)
            self.assertEqual(res["ws_endpoint"], "ws://127.0.0.1:9222/devtools/browser/abc")
            self.assertTrue((Path(tmp) / pid / ".manager.lock").exists())

            # Re-acquiring ProfileLock from another caller fails while held
            second_lock = core.ProfileLock(Path(tmp) / pid)
            with self.assertRaises(RuntimeError):
                second_lock.acquire()

            self.assertTrue(mgr.stop(pid))
            self.assertFalse((Path(tmp) / pid / ".manager.lock").exists())

    def test_api_affiliate_clip_endpoint_and_extension_hygiene(self) -> None:
        ext_dir = Path(__file__).resolve().parent.parent / "extensions" / "affiliate-clipper"
        self.assertFalse((ext_dir / "page_hook.js").exists())
        manifest = json.loads((ext_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertNotIn("clipboardRead", manifest["permissions"])
        self.assertNotIn("tabs", manifest["permissions"])
        self.assertIn("http://127.0.0.1:19995/*", manifest["host_permissions"])
        for cs in manifest["content_scripts"]:
            self.assertNotEqual(cs.get("world"), "MAIN")
        for js_file in ext_dir.glob("*.js"):
            txt = js_file.read_text(encoding="utf-8")
            self.assertNotIn(":8000", txt)
            self.assertNotIn("innerHTML", txt)
            self.assertNotIn("clipboard.readText", txt)
            self.assertNotIn("/api/auto/extension/handshake", txt)

        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            aff_store = ca.AffiliateLinkStore(tpath / "affiliate_links.json")
            c_store = ca.ContentStore(tpath / "contents.json")

            def on_clip(payload: dict) -> dict:
                link = aff_store.upsert({
                    "name": payload["name"],
                    "network": payload.get("network", "Shopee"),
                    "base_url": payload.get("affiliate_url") or payload["base_url"],
                })
                content = c_store.upsert({
                    "title": payload["name"],
                    "platform": payload.get("platform", "Chung"),
                    "caption_template": f"{payload['name']}",
                })
                return {"ok": True, "link": link, "content": content}

            srv = api_server.LocalAPIServer(port=0, auth_token="secret-clip-tok", on_affiliate_clip=on_clip)
            srv.start()
            try:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                req_unauth = urllib.request.Request(
                    f"{srv.base_url}/api/v2/affiliate/clip",
                    data=json.dumps({"name": "SP Test", "base_url": "https://shopee.vn/item"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    opener.open(req_unauth, timeout=5)
                self.assertEqual(ctx.exception.code, 401)

                req_ok = urllib.request.Request(
                    f"{srv.base_url}/api/v2/affiliate/clip",
                    data=json.dumps({"name": "SP Test", "network": "Shopee", "base_url": "https://shopee.vn/item"}).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": "Bearer secret-clip-tok",
                    },
                    method="POST",
                )
                with opener.open(req_ok, timeout=5) as resp:
                    self.assertEqual(resp.status, 201)
                    body = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(body["ok"])
                self.assertEqual(len(aff_store.links), 1)
                self.assertEqual(len(c_store.contents), 1)
            finally:
                srv.stop()


if __name__ == "__main__":
    unittest.main()
