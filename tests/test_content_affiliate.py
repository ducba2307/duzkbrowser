from __future__ import annotations

import json
import random
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from content_affiliate import (
    AFFILIATE_NETWORKS,
    CONTENT_PLATFORMS,
    AffiliateLinkStore,
    ContentStore,
    build_tracked_affiliate_url,
    render_spintax,
    slugify,
)


class TestRenderSpintax(unittest.TestCase):
    def test_empty_and_plain_text(self) -> None:
        self.assertEqual(render_spintax(""), "")
        self.assertEqual(render_spintax("Hello world"), "Hello world")
        with self.assertRaises(TypeError):
            render_spintax(None)  # type: ignore[arg-type]

    def test_flat_spintax_deterministic_with_rng(self) -> None:
        template = "{Xin chào|Chào bạn|Hello} mọi người!"
        out1 = render_spintax(template, rng=random.Random(42))
        out2 = render_spintax(template, rng=random.Random(42))
        self.assertEqual(out1, out2)
        self.assertIn(out1, {"Xin chào mọi người!", "Chào bạn mọi người!", "Hello mọi người!"})

        seen = {render_spintax(template, rng=random.Random(seed)) for seed in range(40)}
        self.assertEqual(
            seen,
            {"Xin chào mọi người!", "Chào bạn mọi người!", "Hello mọi người!"},
        )

    def test_nested_spintax_and_empty_option(self) -> None:
        template = "{Mua|Đặt {ngay|liền|{hôm nay|bây giờ}}} {rất |}nhanh!"
        allowed = {
            f"{verb} {adv}nhanh!"
            for verb in ("Mua", "Đặt ngay", "Đặt liền", "Đặt hôm nay", "Đặt bây giờ")
            for adv in ("rất ", "")
        }
        seen = {render_spintax(template, rng=random.Random(seed)) for seed in range(200)}
        self.assertTrue(seen.issubset(allowed))
        self.assertEqual(seen, allowed)

    def test_variables_and_spintax_combined(self) -> None:
        template = "{Xem tại {{ channel_url }}|Mua ngay tại {{affiliate_url}}} - {{profile_name}} ({{missing}})"
        variables = {
            "profile_name": "Shop Mỹ Phẩm",
            "channel_url": "https://youtube.com/@shop",
            "affiliate_url": "https://shope.ee/abc?x=1|2",
            "none_val": None,
        }
        seen = {
            render_spintax(template, variables=variables, rng=random.Random(seed))
            for seed in range(30)
        }
        self.assertEqual(
            seen,
            {
                "Xem tại https://youtube.com/@shop - Shop Mỹ Phẩm ({{missing}})",
                "Mua ngay tại https://shope.ee/abc?x=1|2 - Shop Mỹ Phẩm ({{missing}})",
            },
        )

    def test_single_brace_and_unclosed_brace_safe(self) -> None:
        self.assertEqual(render_spintax("Keep {literal} intact"), "Keep {literal} intact")
        result = render_spintax("Unclosed {prefix {a|b}", rng=random.Random(7))
        self.assertIn(result, {"Unclosed {prefix a", "Unclosed {prefix b"})


class TestContentStore(unittest.TestCase):
    def test_load_missing_and_empty_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "contents.json"
            store = ContentStore(path)
            self.assertEqual(store.list_items(), [])

            path.write_text("", encoding="utf-8")
            self.assertEqual(store.load(), [])

    def test_upsert_filter_update_and_remove(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "contents.json"
            store = ContentStore(path)

            created_tt = store.upsert(
                {
                    "title": "Review Son Môi",
                    "platform": "tiktok",
                    "caption_template": "{Hot|Mới} {{affiliate_url}}",
                    "hashtags": ["#review", "#tiktokshop"],
                    "media_folder": "D:/Media/SonMoi",
                    "notes": "Video 30s",
                }
            )
            uuid.UUID(created_tt["id"])
            self.assertEqual(created_tt["platform"], "TikTok")
            self.assertEqual(created_tt["hashtags"], "#review #tiktokshop")
            self.assertTrue(created_tt["created_at"])

            created_fb = store.upsert(
                {
                    "title": "Bài Seeding FB",
                    "platform": "Facebook",
                    "caption_template": "Deal hời hôm nay",
                }
            )
            self.assertEqual(len(store.list_items()), 2)
            self.assertEqual([x["id"] for x in store.list_items("TikTok")], [created_tt["id"]])
            self.assertEqual([x["id"] for x in store.list_items("facebook")], [created_fb["id"]])
            self.assertEqual(store.list_items("YouTube"), [])

            # Returned items are deep copies; mutating them does not mutate store state
            snapshot = store.list_items()
            snapshot[0]["title"] = "Mutated"
            self.assertEqual(store.get(created_tt["id"])["title"], "Review Son Môi")

            # Partial update preserves created_at and untouched fields
            updated = store.upsert(
                {
                    "id": created_tt["id"],
                    "notes": "Video 45s",
                }
            )
            self.assertEqual(updated["created_at"], created_tt["created_at"])
            self.assertEqual(updated["title"], "Review Son Môi")
            self.assertEqual(updated["notes"], "Video 45s")

            # Verify JSON structure on disk under key "contents"
            disk_payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertIn("contents", disk_payload)
            self.assertEqual(len(disk_payload["contents"]), 2)

            # Reload from disk in fresh instance
            reloaded = ContentStore(path)
            self.assertEqual(len(reloaded.list_items()), 2)
            self.assertEqual(reloaded.get(created_tt["id"])["notes"], "Video 45s")

            # Remove
            self.assertTrue(reloaded.remove(created_tt["id"]))
            self.assertFalse(reloaded.remove("does-not-exist"))
            self.assertEqual(len(reloaded.list_items()), 1)

    def test_validation_and_malformed_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "contents.json"
            store = ContentStore(path)

            with self.assertRaises(ValueError):
                store.upsert({"title": "   ", "platform": "TikTok"})
            with self.assertRaises(ValueError):
                store.upsert({"title": "Valid", "platform": "Instagram"})

            default_item = store.upsert({"title": "Generic"})
            self.assertEqual(default_item["platform"], "Chung")
            self.assertIn(default_item["platform"], CONTENT_PLATFORMS)

            path.write_text(json.dumps({"wrong_key": []}), encoding="utf-8")
            with self.assertRaises(ValueError):
                store.load()

    def test_concurrent_upserts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "contents.json"
            store = ContentStore(path)
            errors: list[Exception] = []

            def worker(idx: int) -> None:
                try:
                    for j in range(5):
                        store.upsert(
                            {
                                "title": f"Item {idx}-{j}",
                                "platform": CONTENT_PLATFORMS[(idx + j) % len(CONTENT_PLATFORMS)],
                            }
                        )
                except Exception as exc:  # pragma: no cover
                    errors.append(exc)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            self.assertEqual(errors, [])
            self.assertEqual(len(ContentStore(path).list_items()), 20)


class TestAffiliateLinkStore(unittest.TestCase):
    def test_upsert_filter_update_and_remove(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "links.json"
            store = AffiliateLinkStore(path)

            shopee = store.upsert(
                {
                    "name": "Tai nghe Bluetooth",
                    "network": "Shopee",
                    "base_url": "https://shopee.vn/product/123?utm_content=top#detail",
                    "default_utm_campaign": "flash_sale",
                    "commission_note": "Hoa hồng 12%",
                }
            )
            uuid.UUID(shopee["id"])
            self.assertEqual(shopee["network"], "Shopee")
            self.assertTrue(shopee["created_at"])

            tt_shop = store.upsert(
                {
                    "name": "Kem chống nắng",
                    "network": "tiktok shop",
                    "base_url": "https://shop.tiktok.com/view/product/999",
                }
            )
            self.assertEqual(tt_shop["network"], "TikTok Shop")

            other = store.upsert(
                {
                    "name": "Deal khác",
                    "base_url": "http://example.com/offer",
                }
            )
            self.assertEqual(other["network"], "Khác")
            self.assertIn(other["network"], AFFILIATE_NETWORKS)

            self.assertEqual(len(store.list_items()), 3)
            self.assertEqual([x["id"] for x in store.list_items("Shopee")], [shopee["id"]])
            self.assertEqual([x["id"] for x in store.list_items("tiktok shop")], [tt_shop["id"]])

            updated = store.upsert({"id": shopee["id"], "commission_note": "15%"})
            self.assertEqual(updated["created_at"], shopee["created_at"])
            self.assertEqual(updated["commission_note"], "15%")

            disk_payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertIn("links", disk_payload)
            self.assertEqual(len(disk_payload["links"]), 3)

            reloaded = AffiliateLinkStore(path)
            self.assertEqual(len(reloaded.list_items()), 3)
            self.assertTrue(reloaded.remove(tt_shop["id"]))
            self.assertFalse(reloaded.remove("missing-id"))
            self.assertEqual(len(reloaded.list_items()), 2)

    def test_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AffiliateLinkStore(Path(tmp) / "links.json")
            for bad in [
                {"name": "", "base_url": "https://shopee.vn/a"},
                {"name": "Bad URL", "base_url": "ftp://shopee.vn/a"},
                {"name": "No scheme", "base_url": "shopee.vn/a"},
                {"name": "No host", "base_url": "https://"},
                {"name": "Bad net", "network": "UnknownNet", "base_url": "https://shopee.vn/a"},
            ]:
                with self.subTest(bad=bad):
                    with self.assertRaises(ValueError):
                        store.upsert(bad)


class TestBuildTrackedAffiliateUrl(unittest.TestCase):
    def test_slugify_vietnamese_and_symbols(self) -> None:
        self.assertEqual(slugify("Kênh Review Đồ Gia Dụng #1"), "kenh-review-do-gia-dung-1")
        self.assertEqual(slugify("  TikTok_Shop  VN!! "), "tiktok-shop-vn")
        self.assertEqual(slugify(""), "")

    def test_preserves_existing_query_and_fragment(self) -> None:
        tracked = build_tracked_affiliate_url(
            "https://shopee.vn/item/123?ref=abc&tag=1&tag=2#reviews",
            profile_name="Kênh Đánh Giá Số 1",
            utm_campaign="tet_2026",
        )
        parsed = urlparse(tracked)
        self.assertEqual(parsed.scheme, "https")
        self.assertEqual(parsed.netloc, "shopee.vn")
        self.assertEqual(parsed.path, "/item/123")
        self.assertEqual(parsed.fragment, "reviews")

        qs = parse_qs(parsed.query)
        self.assertEqual(qs["ref"], ["abc"])
        self.assertEqual(qs["tag"], ["1", "2"])
        self.assertEqual(qs["utm_source"], ["kenh-danh-gia-so-1"])
        self.assertEqual(qs["utm_medium"], ["affiliate"])
        self.assertEqual(qs["utm_campaign"], ["tet_2026"])
        self.assertEqual(qs["sub_id"], ["kenh-danh-gia-so-1"])

    def test_explicit_source_and_sub_id_override_profile_slug(self) -> None:
        tracked = build_tracked_affiliate_url(
            "http://example.com/go?utm_source=old",
            profile_name="Ignored Profile",
            utm_source="fb_page_1",
            utm_medium="social",
            sub_id="sub_99",
        )
        qs = parse_qs(urlparse(tracked).query)
        self.assertEqual(qs["utm_source"], ["fb_page_1"])
        self.assertEqual(qs["utm_medium"], ["social"])
        self.assertEqual(qs["sub_id"], ["sub_99"])
        self.assertNotIn("utm_campaign", qs)

    def test_invalid_urls_raise_value_error(self) -> None:
        for bad_url in ["", "shopee.vn/item", "ftp://example.com", "javascript:alert(1)", "https://"]:
            with self.subTest(bad_url=bad_url):
                with self.assertRaises(ValueError):
                    build_tracked_affiliate_url(bad_url, profile_name="Test")


if __name__ == "__main__":
    unittest.main()
