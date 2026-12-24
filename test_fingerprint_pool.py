"""Unit tests for fingerprint_pool.py."""

from __future__ import annotations

import random
import unittest

import fingerprint_pool as fp


class TestFingerprintPool(unittest.TestCase):
    def test_presets_cover_windows_macos_ios_android(self) -> None:
        self.assertGreaterEqual(len(fp.list_device_presets(device_mode="desktop", persona="windows")), 4)
        self.assertGreaterEqual(len(fp.list_device_presets(device_mode="desktop", persona="macos")), 2)
        self.assertGreaterEqual(len(fp.list_device_presets(device_mode="mobile_ios")), 2)
        self.assertGreaterEqual(len(fp.list_device_presets(device_mode="mobile_android")), 2)

    def test_smart_random_deterministic_with_rng(self) -> None:
        rng = random.Random(42)
        win_cfg = fp.pick_smart_device_config(persona="windows", device_mode="desktop", rng=rng)
        self.assertEqual(win_cfg["persona"], "windows")
        self.assertEqual(win_cfg["device_mode"], "desktop")
        self.assertTrue(win_cfg["fp_gpu_renderer"])

        ios_cfg = fp.pick_smart_device_config(device_mode="mobile_ios", rng=rng)
        self.assertEqual(ios_cfg["device_mode"], "mobile_ios")
        self.assertTrue(ios_cfg["is_mobile"])

    def test_mobile_context_kwargs(self) -> None:
        self.assertEqual(fp.get_mobile_context_kwargs({"device_mode": "desktop"}), {})
        kwargs = fp.get_mobile_context_kwargs({"device_mode": "mobile_ios", "mobile_preset": "ios-iphone15pro"})
        self.assertTrue(kwargs["is_mobile"])
        self.assertTrue(kwargs["has_touch"])
        self.assertEqual(kwargs["viewport"], {"width": 393, "height": 852})
        self.assertIn("iPhone", kwargs["user_agent"])

    def test_uniqueness_checker_detects_mismatches_and_duplicates(self) -> None:
        good = fp.get_device_preset("win11-rtx3060-1080p")
        good["id"] = "p1"
        res_ok = fp.check_profile_uniqueness(good, [good])
        self.assertEqual(res_ok["status"], "ok")
        self.assertEqual(res_ok["score"], 100)

        bad_gpu = {
            "id": "p2",
            "persona": "macos",
            "device_mode": "desktop",
            "fp_gpu_vendor": "Google Inc. (NVIDIA)",
            "fp_gpu_renderer": "ANGLE (NVIDIA Direct3D11)",
            "fp_hardware_concurrency": "2",
            "fp_device_memory": "64",
        }
        res_bad = fp.check_profile_uniqueness(bad_gpu)
        self.assertEqual(res_bad["status"], "warning")
        self.assertEqual(len(res_bad["warnings"]), 2)
        self.assertLess(res_bad["score"], 100)

        dup = dict(good)
        dup["id"] = "p3"
        res_dup = fp.check_profile_uniqueness(dup, [good, dup])
        self.assertEqual(res_dup["status"], "warning")
        self.assertTrue(any("trùng hoàn toàn" in w for w in res_dup["warnings"]))


if __name__ == "__main__":
    unittest.main()
