from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import manager_core as core


class TestManagerCoreV2(unittest.TestCase):
    def test_secure_browser_args_with_verified_chrome_dll_flags(self) -> None:
        profile = core.default_profile()
        profile.update(
            {
                "fp_gpu_vendor": "Google Inc. (NVIDIA)",
                "fp_gpu_renderer": "ANGLE (NVIDIA, RTX 3060)",
                "fp_hardware_concurrency": "8",
                "fp_device_memory": 16,
                "fp_screen_width": "1920",
                "fp_screen_height": "1080",
                "fp_webrtc_ip": "1.2.3.4",
                "fp_location": "10.76,106.66",
                "fp_noise": True,
            }
        )
        args = core.secure_browser_args(12345, profile)
        self.assertIn("--fingerprint=12345", args)
        self.assertIn("--fingerprint-gpu-vendor=Google Inc. (NVIDIA)", args)
        self.assertIn("--fingerprint-gpu-renderer=ANGLE (NVIDIA, RTX 3060)", args)
        self.assertIn("--fingerprint-hardware-concurrency=8", args)
        self.assertIn("--fingerprint-device-memory=16", args)
        self.assertIn("--fingerprint-screen-width=1920", args)
        self.assertIn("--fingerprint-screen-height=1080", args)
        self.assertIn("--fingerprint-webrtc-ip=1.2.3.4", args)
        self.assertIn("--fingerprint-location=10.76,106.66", args)
        self.assertIn("--fingerprint-noise", args)

    def test_brand_spoofing_and_proxy_reputation_and_uniqueness_report(self) -> None:
        profile = core.default_profile()
        profile.update(
            {
                "fp_brand": "Edge",
                "fp_brand_version": "146.0.3856.62",
                "fp_platform_version": "15.0.0",
            }
        )
        args = core.secure_browser_args(54321, profile)
        self.assertIn("--fingerprint-brand=Edge", args)
        self.assertIn("--fingerprint-brand-version=146.0.3856.62", args)
        self.assertIn("--fingerprint-platform-version=15.0.0", args)

        warns = core.geo_warnings(profile, {"ok": True, "reputation": "datacenter"})
        self.assertTrue(any("Datacenter" in w for w in warns))

        bad_prof = {
            "id": "p-bad",
            "name": "Bad",
            "fingerprint_seed": 22222,
            "persona": "macos",
            "device_mode": "desktop",
            "fp_gpu_renderer": "ANGLE (NVIDIA Direct3D11)",
        }
        rep = core.fingerprint_consistency_report([bad_prof], [])
        self.assertEqual(rep["items"][0]["uniqueness_status"], "warning")
        self.assertFalse(rep["items"][0]["ok"])

    def test_binary_capabilities_free_vs_pro(self) -> None:
        free_caps = core.binary_capabilities(
            {"binary": {"installed": True, "version": "146.0.7680.177.5", "tier": "free"}, "license": {"keyed": False}}
        )
        self.assertFalse(free_caps["is_pro"])
        self.assertEqual(free_caps["tier"], "free")
        self.assertIn("--fingerprint-gpu-vendor", free_caps["free_flags"])
        self.assertIn("--fingerprint-portable-cookies", free_caps["pro_only_flags"])

        pro_caps = core.binary_capabilities(
            {"binary": {"installed": True, "version": "146.0.7680.177.5"}, "license": {"keyed": True}}
        )
        self.assertTrue(pro_caps["is_pro"])
        self.assertEqual(pro_caps["tier"], "pro")

    def test_api_config_persistence_and_rotation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(core, "DATA_ROOT", Path(tmp)):
                cfg1 = core.load_api_config()
                self.assertTrue(len(cfg1["token"]) >= 20)
                self.assertEqual(cfg1["port"], 19995)
                self.assertFalse(cfg1["auto_start"])
                self.assertFalse(cfg1["allow_pin_locked"])

                cfg1["auto_start"] = True
                cfg1["allow_pin_locked"] = True
                core.save_api_config(cfg1)

                cfg2 = core.load_api_config()
                self.assertEqual(cfg2["token"], cfg1["token"])
                self.assertTrue(cfg2["auto_start"])
                self.assertTrue(cfg2["allow_pin_locked"])

                cfg3 = core.rotate_api_token()
                self.assertNotEqual(cfg3["token"], cfg1["token"])
                self.assertTrue(cfg3["auto_start"])


if __name__ == "__main__":
    unittest.main()
