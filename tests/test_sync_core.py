"""Unit tests for sync_core.py."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import sync_core


def _enc_a(s: str) -> str:
    return f"MAC_A:{s}"


def _dec_a(s: str) -> str:
    return s.removeprefix("MAC_A:")


def _enc_b(s: str) -> str:
    return f"MAC_B:{s}"


def _dec_b(s: str) -> str:
    return s.removeprefix("MAC_B:")


class TestSyncCore(unittest.TestCase):
    def test_cross_machine_e2e_export_and_import_merge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            machine_a = tmp_path / "machine_a"
            machine_b = tmp_path / "machine_b"
            cloud_dir = tmp_path / "cloud_drive"
            machine_a.mkdir()
            machine_b.mkdir()

            (machine_a / "profiles.json").write_text(
                json.dumps(
                    {
                        "profiles": [
                            {
                                "id": "p1",
                                "name": "FB 01",
                                "proxy_password": _enc_a("px_pass"),
                                "account_password": _enc_a("acc_pass"),
                                "account_2fa_secret": _enc_a("JBSWY3DPEHPK3PXP"),
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            (machine_a / "proxies.json").write_text(
                json.dumps({"proxies": [{"id": "px1", "proxy_server": "http://1.2.3.4:8080", "proxy_password": _enc_a("px_pass")}]}),
                encoding="utf-8",
            )
            (machine_a / "workflows.json").write_text(json.dumps({"workflows": [{"id": "w1", "name": "Warmup"}]}), encoding="utf-8")
            (machine_a / "contents.json").write_text(json.dumps({"contents": [{"id": "c1", "title": "Cap 1"}]}), encoding="utf-8")
            (machine_a / "affiliate_links.json").write_text(json.dumps({"links": [{"id": "l1", "name": "Shopee 1"}]}), encoding="utf-8")

            # Machine B already has p2
            (machine_b / "profiles.json").write_text(
                json.dumps({"profiles": [{"id": "p2", "name": "Local B", "account_password": _enc_b("local_b")}]}),
                encoding="utf-8",
            )

            bundle = cloud_dir / sync_core.DEFAULT_BUNDLE_NAME
            exp_res = sync_core.export_e2e_sync_bundle(
                bundle,
                "secret-pass-123",
                data_root=machine_a,
                decrypt_fn=_dec_a,
            )
            self.assertEqual(exp_res["profiles"], 1)
            self.assertTrue(bundle.is_file())
            self.assertNotIn(b"acc_pass", bundle.read_bytes())

            with self.assertRaises(ValueError):
                sync_core.import_e2e_sync_bundle(bundle, "wrong-pass", data_root=machine_b, encrypt_fn=_enc_b)

            imp_res = sync_core.import_e2e_sync_bundle(
                bundle,
                "secret-pass-123",
                data_root=machine_b,
                encrypt_fn=_enc_b,
                mode="merge",
            )
            self.assertEqual(imp_res["profiles"], 2)

            b_profiles = json.loads((machine_b / "profiles.json").read_text(encoding="utf-8"))["profiles"]
            p1 = next(p for p in b_profiles if p["id"] == "p1")
            self.assertEqual(_dec_b(p1["account_password"]), "acc_pass")
            self.assertEqual(_dec_b(p1["account_2fa_secret"]), "JBSWY3DPEHPK3PXP")
            self.assertEqual(_dec_b(p1["proxy_password"]), "px_pass")

            b_proxies = json.loads((machine_b / "proxies.json").read_text(encoding="utf-8"))["proxies"]
            self.assertEqual(_dec_b(b_proxies[0]["proxy_password"]), "px_pass")

            cfg = sync_core.save_sync_config(machine_b, {"sync_folder": str(cloud_dir)})
            loaded = sync_core.load_sync_config(machine_b)
            self.assertEqual(loaded["sync_folder"], cfg["sync_folder"])


if __name__ == "__main__":
    unittest.main()
