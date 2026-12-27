"""Tests for expanded device fingerprint pool, matrix synthesizer, engine flags, and diversification."""

from __future__ import annotations

import json
import os
import random
import tempfile
import unittest
import urllib.request
from pathlib import Path

import api_server
import cloak_mcp_server as mcp
import duzk_engine
from duzk_engine.engines import (
    CloakLegacy146Adapter,
    FingerprintChromiumAdapter,
    STORAGE_QUOTA_BUCKETS,
)
from duzk_engine.launcher import _resolve_context_kwargs
import fingerprint_pool
import manager_core as core


class TestFingerprintDiversification(unittest.TestCase):
    def test_expanded_preset_pool_and_os_coverage(self) -> None:
        self.assertGreaterEqual(len(fingerprint_pool.REAL_DEVICE_CONFIGS), 36)
        personas = {cfg.get("persona") for cfg in fingerprint_pool.REAL_DEVICE_CONFIGS}
        modes = {cfg.get("device_mode") for cfg in fingerprint_pool.REAL_DEVICE_CONFIGS}
        self.assertTrue({"windows", "macos", "linux"}.issubset(personas))
        self.assertEqual(modes, {"desktop", "mobile_ios", "mobile_android"})

        # Original baseline preset IDs preserved with extended attributes
        win_base = fingerprint_pool.get_device_preset("win11-rtx3060-1080p")
        ios_base = fingerprint_pool.get_device_preset("ios-iphone15pro")
        self.assertIsNotNone(win_base)
        self.assertIsNotNone(ios_base)
        assert win_base is not None and ios_base is not None
        self.assertEqual(win_base["fp_storage_quota"], "131072")
        self.assertEqual(win_base["fp_taskbar_height"], "48")
        self.assertEqual(win_base["fp_dpr"], "1")
        self.assertEqual(ios_base["device_scale_factor"], 3.0)

    def test_matrix_synthesizer_60_profiles_zero_collisions(self) -> None:
        rng = random.Random(20261226)
        taken: set[tuple] = set()
        generated: list[dict] = []
        for idx in range(60):
            persona = ("windows", "windows", "windows", "macos", "linux")[idx % 5]
            cfg = fingerprint_pool.synthesize_device_config(
                persona=persona,
                device_mode="desktop",
                avoid_signatures=taken,
                rng=rng,
            )
            sig = fingerprint_pool.profile_hardware_signature(cfg)
            self.assertNotIn(sig, taken, f"Collision on index {idx}: {sig}")
            taken.add(sig)
            generated.append(cfg)

        self.assertEqual(len(taken), 60)
        for cfg in generated:
            res = fingerprint_pool.check_profile_uniqueness(cfg, generated)
            self.assertEqual(res["status"], "ok", f"Unexpected warnings for {cfg}: {res}")
            self.assertIn(cfg["humanize_mode"], fingerprint_pool.HUMANIZE_MODES)
            self.assertIn(cfg["fp_color_scheme"], fingerprint_pool.COLOR_SCHEME_CHOICES)
            self.assertIn(cfg["fp_webrtc_policy"], fingerprint_pool.WEBRTC_POLICY_CHOICES)
            self.assertTrue(int(cfg["fp_storage_quota"]) >= 8192)

    def test_batch_diversify_repairs_duplicates_and_preserves_seeds(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            store = core.ProfileStore(root / "profiles.json")
            base_preset = fingerprint_pool.get_device_preset("win11-rtx3060-1080p")
            assert base_preset is not None

            records: list[dict] = []
            # 1 unique macOS profile + 3 colliding Win11 clones + 5 unconfigured profiles
            mac_preset = fingerprint_pool.get_device_preset("mac-m2-1440")
            assert mac_preset is not None
            records.append({"name": "Mac-Unique", **mac_preset})
            for idx in range(3):
                records.append({"name": f"Clone-{idx}", **base_preset})
            for idx in range(5):
                records.append({"name": f"Empty-{idx}"})

            created = store.create_many(records)
            original_seeds = {p["id"]: p["fingerprint_seed"] for p in created}

            res = core.diversify_profiles(store, force_duplicates=True, force_all=False, include_params=True)
            self.assertTrue(res["ok"])
            self.assertEqual(res["filled_missing"], 5)
            self.assertEqual(res["repaired_duplicates"], 2)

            # Reload from disk to confirm persistence & strict seed immutability
            reloaded = core.ProfileStore(root / "profiles.json")
            self.assertEqual(len(reloaded.profiles), 9)
            sigs = {fingerprint_pool.profile_hardware_signature(p) for p in reloaded.profiles}
            self.assertEqual(len(sigs), 9)
            for prof in reloaded.profiles:
                self.assertEqual(prof["fingerprint_seed"], original_seeds[prof["id"]])
                uniq = fingerprint_pool.check_profile_uniqueness(prof, reloaded.profiles)
                self.assertEqual(uniq["status"], "ok", f"Coherence failure on {prof['name']}: {uniq}")

            # Full re-shuffle preserves seeds and spreads across Win/Mac/Linux
            res_all = core.diversify_profiles(reloaded, force_all=True, include_params=True)
            self.assertTrue(res_all["ok"])
            self.assertEqual(res_all["updated"], 9)
            for prof in reloaded.profiles:
                self.assertEqual(prof["fingerprint_seed"], original_seeds[prof["id"]])
            personas = {p["persona"] for p in reloaded.profiles}
            self.assertTrue({"windows", "macos", "linux"}.issubset(personas))

    def test_engine_and_launcher_emit_extended_flags_and_kwargs(self) -> None:
        self.assertEqual(len(STORAGE_QUOTA_BUCKETS), 16)
        with tempfile.TemporaryDirectory() as tmpdir:
            fonts_dir = Path(tmpdir) / "fonts"
            fonts_dir.mkdir()
            (fonts_dir / "sample.ttf").write_bytes(b"0")

            legacy = CloakLegacy146Adapter()
            prof = {
                "persona": "linux",
                "device_mode": "desktop",
                "fp_brand": "Brave",
                "fp_brand_version": "1.90.146",
                "fp_platform_version": "6.8.0",
                "fp_gpu_vendor": "Google Inc. (AMD)",
                "fp_gpu_renderer": "ANGLE (AMD, AMD Radeon RX 6700 XT, OpenGL 4.6)",
                "fp_hardware_concurrency": "16",
                "fp_device_memory": "32",
                "fp_screen_width": "2560",
                "fp_screen_height": "1440",
                "fp_storage_quota": "131072",
                "fp_taskbar_height": "52",
                "fp_color_scheme": "dark",
                "fp_dpr": "1.5",
                "fp_webrtc_policy": "disable_non_proxied_udp",
                "fp_accept_lang": "en-US,en;q=0.9",
                "fp_fonts_dir": str(fonts_dir),
                "fp_noise": True,
            }
            args = legacy.build_fingerprint_args(54321, prof, binary_version="146.0.7680.177.5")
            self.assertIn("--fingerprint-platform=linux", args)
            self.assertIn("--fingerprint-storage-quota=131072", args)
            self.assertIn("--force-dark-mode", args)
            # Desktop profiles must NOT emit --force-device-scale-factor (prevents giant 150-200% zoom)
            self.assertNotIn("--force-device-scale-factor=1.5", args)
            self.assertIn("--force-webrtc-ip-handling-policy=disable_non_proxied_udp", args)
            self.assertIn("--accept-lang=en-US,en;q=0.9", args)
            self.assertIn(f"--fingerprint-fonts-dir={fonts_dir}", args)

            # Mobile or explicit opt-in fp_force_scale_factor emits --force-device-scale-factor
            mob_args = legacy.build_fingerprint_args(54321, {**prof, "device_mode": "mobile_android", "fp_dpr": "2.5"}, binary_version="146.0.7680.177.5")
            self.assertIn("--force-device-scale-factor=2.5", mob_args)

            # Windows taskbar override
            win_prof = {**prof, "persona": "windows", "fp_taskbar_height": "52"}
            win_args = legacy.build_fingerprint_args(54321, win_prof, binary_version="146.0.7680.177.5")
            self.assertIn("--fingerprint-taskbar-height=52", win_args)

            # FingerprintChromiumAdapter disables crashing C++ canvas patch and preserves --accept-lang
            fpc = FingerprintChromiumAdapter()
            fpc_args = fpc.build_fingerprint_args(54321, prof, binary_version="150.0.7871.186")
            self.assertIn("--force-dark-mode", fpc_args)
            self.assertNotIn("--force-device-scale-factor=1.5", fpc_args)
            self.assertIn("--disable-spoofing=canvas", fpc_args)
            built = duzk_engine.build_args(
                False,
                fpc_args,
                engine_kind="fingerprint_chromium",
                locale="vi-VN",
                timezone="Asia/Ho_Chi_Minh",
                headless=False,
            )
            self.assertIn("--accept-lang=en-US,en;q=0.9", built)
            if os.name == "nt":
                self.assertTrue(any("AutoDeElevate" in a for a in built))

            # Runtime context kwargs normalize 'auto' color_scheme and prevent no_viewport + device_scale_factor crash
            auto_ctx = _resolve_context_kwargs(None, None, "auto", {"device_scale_factor": 1.5, "no_viewport": True})
            self.assertNotIn("color_scheme", auto_ctx)
            self.assertNotIn("device_scale_factor", auto_ctx)

            rt = fingerprint_pool.get_runtime_context_kwargs({"device_mode": "desktop", "fp_color_scheme": "dark"})
            self.assertEqual(rt, {"color_scheme": "dark"})

            # preflight honors fp_fonts_dir too
            preflight = core.preflight_profile({"fingerprint_seed": 54321, "fp_fonts_dir": str(Path(tmpdir) / "missing")}, [], [])
            codes = {issue["code"] for issue in preflight["issues"]}
            self.assertIn("missing_fonts_dir", codes)

    def test_mcp_and_rest_diversify_fingerprints_contract(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            data_root = Path(tmpdir)
            store = core.ProfileStore(data_root / "profiles.json")
            store.create_many([{"name": "P1"}, {"name": "P2"}])

            backend = mcp.HybridBackend(
                data_root=data_root,
                api_config_loader=lambda: {"port": 9, "token": "tok"},
                profile_store_factory=lambda: core.ProfileStore(data_root / "profiles.json"),
            )
            srv = mcp.McpStdioServer(backend=backend)
            resp = srv._call_tool("diversify_fingerprints", {"include_params": True})
            self.assertFalse(resp["isError"])
            payload = json.loads(resp["content"][0]["text"])
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["filled_missing"], 2)

            api_srv = api_server.LocalAPIServer(
                host=api_server.DEFAULT_HOST,
                port=0,
                auth_token="tok",
                on_diversify_fingerprints=lambda body: core.diversify_profiles(
                    core.ProfileStore(data_root / "profiles.json"),
                    force_all=bool(body.get("force_all", False)),
                ),
            )
            api_srv.start()
            try:
                req = urllib.request.Request(
                    f"{api_srv.base_url}/api/v2/profiles/diversify-fingerprints",
                    data=json.dumps({"force_all": True}).encode("utf-8"),
                    headers={"Authorization": "Bearer tok", "Content-Type": "application/json"},
                    method="POST",
                )
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(req, timeout=5) as http_resp:
                    self.assertEqual(http_resp.status, 200)
                    body = json.loads(http_resp.read().decode("utf-8"))
                    self.assertTrue(body["ok"])
                    self.assertEqual(body["updated"], 2)
            finally:
                api_srv.stop()

    def test_engine_capabilities_fallback_and_coherence_guards(self) -> None:
        from duzk_engine import engines

        leg_caps = engines.engine_capabilities("chromium_legacy")
        fpc_caps = engines.engine_capabilities("fingerprint_chromium")
        self.assertTrue(leg_caps["gpu_spoof"])
        self.assertTrue(leg_caps["storage_quota"])
        self.assertTrue(leg_caps["screen_override"])
        self.assertFalse(fpc_caps["gpu_spoof"])
        self.assertFalse(fpc_caps["storage_quota"])
        self.assertFalse(fpc_caps["screen_override"])

        # Fallback order must choose chromium_legacy over fingerprint_chromium when desired kind is missing
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            leg = root / "chromium-146.0.7680.177.5"
            leg.mkdir()
            (leg / "chrome.exe").write_bytes(b"MZ")
            fpc = root / "fingerprint-chromium-158.0.8127.107"
            fpc.mkdir()
            (fpc / "chrome.exe").write_bytes(b"MZ")
            picked = engines.resolve_browser_binary(
                preferred_kind="fingerprint_chromium",
                preferred_version="999.0.0.0",
                cache_roots=[root],
            )
            self.assertEqual(picked["kind"], "chromium_legacy")

        # Preflight reports runtime bridge active on fingerprint_chromium, and warns on unbridged webrtc_ip
        prof = {
            **core.default_profile(),
            "id": "p-gap",
            "fingerprint_seed": 22334,
            "fp_gpu_renderer": "ANGLE (NVIDIA, RTX 4060)",
            "fp_storage_quota": "131072",
        }
        sys_fpc = {"binary": {"installed": True, "kind": "fingerprint_chromium", "version": "158.0.8127.107", "core_version": "150.0.7871.186"}, "disk_free_gb": 50}
        pre_bridged = core.preflight_profile(prof, [], [prof], system_info=sys_fpc)
        self.assertIn("engine_runtime_bridge_active", {i["code"] for i in pre_bridged["issues"]})
        self.assertTrue(engines.engine_capabilities("fingerprint_chromium", with_runtime_bridge=True)["gpu_spoof"])

        prof_webrtc = {**prof, "fp_webrtc_ip": "1.2.3.4"}
        pre_gap = core.preflight_profile(prof_webrtc, [], [prof_webrtc], system_info=sys_fpc)
        self.assertIn("engine_capability_gap", {i["code"] for i in pre_gap["issues"]})

        # DuzkEngine v2 runtime bridge creates zero-permission MV3 extension for FP158 & cleans up for Legacy 146
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "prof1"
            pdir.mkdir()
            bdir = duzk_engine.ensure_runtime_bridge_extension(pdir, 22334, prof, engine_kind="fingerprint_chromium")
            self.assertIsNotNone(bdir)
            assert bdir is not None
            manifest = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["permissions"], [])
            self.assertEqual(manifest["content_scripts"][0]["world"], "MAIN")
            js_code = (bdir / "bridge.js").read_text(encoding="utf-8")
            self.assertIn("RTX 4060", js_code)
            self.assertIn("137438953472", js_code)  # 131072 MB in bytes

            none_dir = duzk_engine.ensure_runtime_bridge_extension(pdir, 22334, prof, engine_kind="chromium_legacy")
            self.assertIsNone(none_dir)
            self.assertFalse(bdir.exists())

        # Uniqueness coherence guards for inverted orientation and Windows taskbar on macOS
        bad_mac = {
            "persona": "macos",
            "device_mode": "desktop",
            "fp_taskbar_height": "48",
            "fp_screen_width": "900",
            "fp_screen_height": "1440",
        }
        chk = fingerprint_pool.check_profile_uniqueness(bad_mac)
        self.assertEqual(chk["status"], "warning")
        self.assertGreaterEqual(len(chk["warnings"]), 2)


if __name__ == "__main__":
    unittest.main()
