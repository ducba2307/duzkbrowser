from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from extensions_core import (
    ExtensionEntry,
    bulk_assign_extensions,
    extract_crx_to_zip_bytes,
    install_extension_archive,
    install_extension_folder,
    install_extension_from_webstore,
    list_extensions,
    parse_chrome_webstore_id,
    remove_extension,
)


class MockProfileStore:
    def __init__(self, profiles: list[dict] | None = None) -> None:
        self.profiles = profiles or []
        self.save_calls = 0

    def save(self) -> None:
        self.save_calls += 1


def _make_ext(
    parent: Path,
    folder_name: str,
    manifest: dict | str | None = None,
    extra_file: str = "popup.html",
) -> Path:
    ext_dir = parent / folder_name
    ext_dir.mkdir(parents=True, exist_ok=True)
    if manifest is not None:
        content = manifest if isinstance(manifest, str) else json.dumps(manifest)
        (ext_dir / "manifest.json").write_text(content, encoding="utf-8")
    if extra_file:
        (ext_dir / extra_file).write_text("<html></html>", encoding="utf-8")
    return ext_dir


class TestExtensionsCore(unittest.TestCase):
    def test_extension_entry_dataclass(self) -> None:
        entry = ExtensionEntry(
            slug="my-ext",
            name="My Ext",
            version="1.2.3",
            description="Desc",
            path="C:\\ext\\my-ext",
            valid=True,
        )
        self.assertEqual(entry.id, "my-ext")
        as_dict = entry.to_dict()
        self.assertEqual(as_dict["slug"], "my-ext")
        self.assertEqual(as_dict["id"], "my-ext")
        self.assertTrue(as_dict["valid"])

    def test_list_extensions_nonexistent_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does-not-exist"
            self.assertEqual(list_extensions(missing), [])

    def test_list_extensions_valid_invalid_and_non_extension_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "extensions"
            root.mkdir()

            _make_ext(
                root,
                "alpha-ext",
                {
                    "manifest_version": 3,
                    "name": "Alpha Helper",
                    "version": "1.0.0",
                    "description": "Helps with alpha",
                },
            )
            # Corrupt JSON manifest
            _make_ext(root, "broken-json", "{bad json")
            # Missing name field
            _make_ext(root, "missing-name", {"manifest_version": 3, "version": "0.1"})
            # Folder without manifest.json should be skipped
            (root / "not-an-ext").mkdir()
            # Loose file in root should be skipped
            (root / "README.txt").write_text("hi", encoding="utf-8")

            items = list_extensions(root)
            by_slug = {item["slug"]: item for item in items}

            self.assertEqual(set(by_slug.keys()), {"alpha-ext", "broken-json", "missing-name"})
            self.assertTrue(by_slug["alpha-ext"]["valid"])
            self.assertEqual(by_slug["alpha-ext"]["name"], "Alpha Helper")
            self.assertEqual(by_slug["alpha-ext"]["version"], "1.0.0")
            self.assertEqual(by_slug["alpha-ext"]["description"], "Helps with alpha")
            self.assertEqual(by_slug["alpha-ext"]["id"], "alpha-ext")

            self.assertFalse(by_slug["broken-json"]["valid"])
            self.assertTrue(by_slug["broken-json"]["error"])
            self.assertFalse(by_slug["missing-name"]["valid"])

    def test_install_and_remove_extension(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src_root = tmp_path / "src"
            ext_root = tmp_path / "extensions"
            src_root.mkdir()

            valid_src = _make_ext(
                src_root,
                "My Cool Ext",
                {
                    "manifest_version": 3,
                    "name": "Cool Extension",
                    "version": "2.0.0",
                    "description": "Cool",
                },
            )

            installed = install_extension_folder(valid_src, ext_root)
            self.assertEqual(installed["slug"], "my-cool-ext")
            self.assertTrue(installed["valid"])
            self.assertTrue((ext_root / "my-cool-ext" / "popup.html").is_file())

            # Custom slug + overwrite=False check
            with self.assertRaises(FileExistsError):
                install_extension_folder(valid_src, ext_root, slug="my-cool-ext", overwrite=False)

            installed_custom = install_extension_folder(valid_src, ext_root, slug="custom_slug")
            self.assertEqual(installed_custom["slug"], "custom_slug")
            self.assertTrue((ext_root / "custom_slug" / "manifest.json").is_file())

            # Remove existing and non-existing
            self.assertTrue(remove_extension("my-cool-ext", ext_root))
            self.assertFalse((ext_root / "my-cool-ext").exists())
            self.assertFalse(remove_extension("my-cool-ext", ext_root))
            self.assertFalse(remove_extension("../escape", ext_root))

    def test_install_extension_validation_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ext_root = tmp_path / "extensions"

            with self.assertRaises(ValueError):
                install_extension_folder(tmp_path / "missing", ext_root)

            no_manifest = tmp_path / "no-manifest"
            no_manifest.mkdir()
            with self.assertRaises(ValueError):
                install_extension_folder(no_manifest, ext_root)

            bad_manifest = _make_ext(tmp_path, "bad-manifest", "{not valid")
            with self.assertRaises(ValueError):
                install_extension_folder(bad_manifest, ext_root)

    def test_bulk_assign_add_replace_remove_and_dedupe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ext_a = Path(tmp) / "extensions" / "ext-a"
            ext_b = Path(tmp) / "extensions" / "ext-b"
            ext_a.mkdir(parents=True)
            ext_b.mkdir(parents=True)

            # Relative / different-case variant of ext_a
            ext_a_variant = str(ext_a).upper() if os.name == "nt" else os.path.join(str(ext_a), ".")

            store = MockProfileStore(
                profiles=[
                    {"id": "p1", "extensions": [str(ext_a)]},
                    {"id": "p2", "extensions": []},
                    {"id": "p3", "extensions": [str(ext_a)]},
                ]
            )

            # Add ext_a (duplicate) and ext_b to p1 and p2
            updated = bulk_assign_extensions(
                store,
                ["p1", "p2"],
                [ext_a_variant, str(ext_b), str(ext_b)],
                mode="add",
            )
            self.assertEqual(updated, 2)
            self.assertEqual(store.save_calls, 1)
            self.assertEqual(len(store.profiles[0]["extensions"]), 2)
            self.assertEqual(len(store.profiles[1]["extensions"]), 2)
            # p3 untouched
            self.assertEqual(store.profiles[2]["extensions"], [str(ext_a)])

            # Re-adding same extensions makes 0 changes and does not save
            updated_again = bulk_assign_extensions(store, ["p1"], [ext_a_variant], mode="add")
            self.assertEqual(updated_again, 0)
            self.assertEqual(store.save_calls, 1)

            # Remove ext_a using variant path
            removed = bulk_assign_extensions(store, ["p1", "p2"], [ext_a_variant], mode="remove")
            self.assertEqual(removed, 2)
            self.assertEqual(store.save_calls, 2)
            self.assertEqual(store.profiles[0]["extensions"], [os.path.abspath(str(ext_b))])
            self.assertEqual(store.profiles[1]["extensions"], [os.path.abspath(str(ext_b))])

            # Replace p1 extensions with empty list
            replaced = bulk_assign_extensions(store, ["p1"], [], mode="replace")
            self.assertEqual(replaced, 1)
            self.assertEqual(store.save_calls, 3)
            self.assertEqual(store.profiles[0]["extensions"], [])

            # Invalid mode raises ValueError
            with self.assertRaises(ValueError):
                bulk_assign_extensions(store, ["p1"], [str(ext_a)], mode="merge")

    def test_archive_crx_zip_and_webstore_install(self) -> None:
        import io
        import struct
        import zipfile
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ext_root = tmp_path / "extensions"

            # Build an in-memory extension zip inside a subfolder
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr(
                    "my_ext/manifest.json",
                    json.dumps({"manifest_version": 3, "name": "Zip Ext", "version": "2.1.0"}),
                )
            zip_bytes = buf.getvalue()

            zip_path = tmp_path / "zip-ext.zip"
            zip_path.write_bytes(zip_bytes)
            installed_zip = install_extension_archive(zip_path, ext_root)
            self.assertTrue(installed_zip["valid"])
            self.assertEqual(installed_zip["name"], "Zip Ext")
            self.assertEqual(installed_zip["slug"], "zip-ext")

            # Wrap zip bytes in CRX3 header
            crx3_header = b"header_meta"
            crx3_bytes = b"Cr24" + struct.pack("<II", 3, len(crx3_header)) + crx3_header + zip_bytes
            self.assertEqual(extract_crx_to_zip_bytes(crx3_bytes), zip_bytes)

            crx_path = tmp_path / "crx-ext.crx"
            crx_path.write_bytes(crx3_bytes)
            installed_crx = install_extension_archive(crx_path, ext_root)
            self.assertEqual(installed_crx["slug"], "crx-ext")
            self.assertEqual(installed_crx["version"], "2.1.0")

            # Parse Chrome Web Store URL & bare ID
            ext_id = "cjpalhdlnbpafiamejdnhcphjbkeiagm"
            cws_url = f"https://chromewebstore.google.com/detail/ublock-origin/{ext_id}?hl=en"
            self.assertEqual(parse_chrome_webstore_id(cws_url), ext_id)
            self.assertEqual(parse_chrome_webstore_id(ext_id), ext_id)
            with self.assertRaises(ValueError):
                parse_chrome_webstore_id("not-an-id")

            # Mock httpx.Client for Chrome Web Store download
            fake_resp = mock.Mock(status_code=200, content=crx3_bytes)
            fake_client = mock.MagicMock()
            fake_client.__enter__.return_value = fake_client
            fake_client.get.return_value = fake_resp
            with mock.patch("httpx.Client", return_value=fake_client):
                installed_cws = install_extension_from_webstore(cws_url, ext_root)
            self.assertEqual(installed_cws["slug"], ext_id)
            self.assertEqual(installed_cws["name"], "Zip Ext")


if __name__ == "__main__":
    unittest.main()
