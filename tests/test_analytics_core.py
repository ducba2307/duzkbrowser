"""Unit tests for analytics_core.py."""

from __future__ import annotations

import csv
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

import analytics_core
import manager_core
import xlsx_lite


class TestParseMetricNumber(unittest.TestCase):
    def test_integers_and_floats(self) -> None:
        self.assertEqual(analytics_core.parse_metric_number(0), 0)
        self.assertEqual(analytics_core.parse_metric_number(42), 42)
        self.assertEqual(analytics_core.parse_metric_number(123456), 123456)
        self.assertEqual(analytics_core.parse_metric_number(1234.6), 1235)
        self.assertEqual(analytics_core.parse_metric_number(-50), -50)

    def test_grouped_numbers(self) -> None:
        self.assertEqual(analytics_core.parse_metric_number("1,234"), 1234)
        self.assertEqual(analytics_core.parse_metric_number("1,234,567"), 1234567)
        self.assertEqual(analytics_core.parse_metric_number("1.234"), 1234)
        self.assertEqual(analytics_core.parse_metric_number("1.234.567"), 1234567)
        self.assertEqual(analytics_core.parse_metric_number("1 234 567"), 1234567)
        self.assertEqual(analytics_core.parse_metric_number("+2,500"), 2500)

    def test_english_suffixes(self) -> None:
        self.assertEqual(analytics_core.parse_metric_number("1.2K"), 1200)
        self.assertEqual(analytics_core.parse_metric_number("1.2k"), 1200)
        self.assertEqual(analytics_core.parse_metric_number("3.5M"), 3_500_000)
        self.assertEqual(analytics_core.parse_metric_number("1B"), 1_000_000_000)
        self.assertEqual(analytics_core.parse_metric_number("2.25 M"), 2_250_000)
        self.assertEqual(analytics_core.parse_metric_number("1.5 billion"), 1_500_000_000)

    def test_vietnamese_suffixes(self) -> None:
        self.assertEqual(analytics_core.parse_metric_number("1,2 N"), 1200)
        self.assertEqual(analytics_core.parse_metric_number("1,2\u00a0N"), 1200)
        self.assertEqual(analytics_core.parse_metric_number("1,2 nghìn"), 1200)
        self.assertEqual(analytics_core.parse_metric_number("1,5 Tr"), 1_500_000)
        self.assertEqual(analytics_core.parse_metric_number("1,5 Tr."), 1_500_000)
        self.assertEqual(analytics_core.parse_metric_number("1,5 triệu"), 1_500_000)
        self.assertEqual(analytics_core.parse_metric_number("2,3 tỷ"), 2_300_000_000)
        self.assertEqual(analytics_core.parse_metric_number("10 ngàn"), 10_000)

    def test_invalid_inputs_return_none(self) -> None:
        for bad in (
            None,
            "",
            "   ",
            "--",
            "N/A",
            "abc",
            True,
            False,
            float("nan"),
            float("inf"),
            "2026-01-01",
            "v1.2",
        ):
            with self.subTest(bad=bad):
                self.assertIsNone(analytics_core.parse_metric_number(bad))


class TestChannelMetricsStore(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.store_path = self.tmp_dir / "channel_metrics.json"
        self.store = analytics_core.ChannelMetricsStore(self.store_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_default_path(self) -> None:
        default_store = analytics_core.ChannelMetricsStore()
        self.assertEqual(default_store.path, manager_core.DATA_ROOT / "channel_metrics.json")

    def test_record_and_list_newest_first_and_filters(self) -> None:
        self.store.record_snapshot(
            profile_id="p1",
            profile_name="Shop A",
            platform="TikTok",
            url="https://www.tiktok.com/tiktokstudio",
            followers=1000,
            views="12.5K",
            likes=800,
            videos=10,
            timestamp="2026-05-01T08:00:00",
        )
        self.store.record_snapshot(
            profile_id="p1",
            profile_name="Shop A",
            platform="TikTok",
            url="https://www.tiktok.com/tiktokstudio",
            followers=1250,
            views="15,0 N",
            likes=950,
            videos=12,
            timestamp="2026-05-02T08:00:00",
        )
        self.store.record_snapshot(
            profile_id="p2",
            profile_name="YT Channel B",
            platform="YouTube",
            url="https://studio.youtube.com/",
            followers=5000,
            views=120000,
            likes=4200,
            videos=35,
            timestamp="2026-05-02T09:00:00",
        )

        # Verify atomic JSON structure on disk
        raw = json.loads(self.store_path.read_text(encoding="utf-8"))
        self.assertEqual(raw["version"], 1)
        self.assertEqual(len(raw["snapshots"]), 3)

        # Reload in a fresh store instance
        reloaded = analytics_core.ChannelMetricsStore(self.store_path)
        all_snaps = reloaded.list_snapshots()
        self.assertEqual(len(all_snaps), 3)
        self.assertEqual(all_snaps[0]["profile_id"], "p2")
        self.assertEqual(all_snaps[1]["followers"], 1250)
        self.assertEqual(all_snaps[2]["followers"], 1000)

        # Filter by profile_id and platform
        p1_snaps = reloaded.list_snapshots(profile_id="p1", platform="tiktok")
        self.assertEqual(len(p1_snaps), 2)
        self.assertEqual(p1_snaps[0]["views"], 15000)
        self.assertEqual(p1_snaps[1]["views"], 12500)

        # Limit respected
        limited = reloaded.list_snapshots(limit=1)
        self.assertEqual(len(limited), 1)
        self.assertEqual(limited[0]["profile_id"], "p2")

    def test_summarize_channels_deltas(self) -> None:
        self.store.record_snapshot(
            profile_id="p1",
            profile_name="Shop A",
            platform="TikTok",
            followers=1000,
            views=10000,
            likes=500,
            videos=8,
            timestamp="2026-05-01T10:00:00",
        )
        self.store.record_snapshot(
            profile_id="p1",
            profile_name="Shop A",
            platform="TikTok",
            followers=1350,
            views=14200,
            likes=720,
            videos=9,
            timestamp="2026-05-02T10:00:00",
        )
        self.store.record_snapshot(
            profile_id="p2",
            profile_name="FB Page",
            platform="Facebook",
            followers=2400,
            views=None,
            likes=1800,
            videos=5,
            timestamp="2026-05-02T11:00:00",
        )

        summaries = self.store.summarize_channels()
        self.assertEqual(len(summaries), 2)

        by_key = {(s["profile_id"], s["platform"]): s for s in summaries}
        tk = by_key[("p1", "TikTok")]
        self.assertEqual(tk["followers"], 1350)
        self.assertEqual(tk["delta_followers"], 350)
        self.assertEqual(tk["delta_views"], 4200)
        self.assertEqual(tk["delta_likes"], 220)
        self.assertEqual(tk["snapshot_count"], 2)

        fb = by_key[("p2", "Facebook")]
        self.assertEqual(fb["followers"], 2400)
        self.assertIsNone(fb["delta_followers"])
        self.assertIsNone(fb["delta_views"])
        self.assertIsNone(fb["delta_likes"])
        self.assertEqual(fb["snapshot_count"], 1)

    def test_export_report_csv_and_xlsx(self) -> None:
        self.store.record_snapshot(
            profile_id="p1",
            profile_name="Kênh TikTok 1",
            platform="TikTok",
            followers=1000,
            views=20000,
            likes=1500,
            videos=12,
            timestamp="2026-05-01T08:00:00",
        )
        self.store.record_snapshot(
            profile_id="p1",
            profile_name="Kênh TikTok 1",
            platform="TikTok",
            followers=1200,
            views=25000,
            likes=1900,
            videos=14,
            timestamp="2026-05-02T08:00:00",
        )
        self.store.record_snapshot(
            profile_id="p2",
            profile_name="YouTube Main",
            platform="YouTube",
            followers=8500,
            views=340000,
            likes=12000,
            videos=40,
            timestamp="2026-05-02T09:00:00",
        )

        # CSV export (all platforms)
        csv_path = self.tmp_dir / "reports" / "analytics.csv"
        res_csv = self.store.export_report(csv_path)
        self.assertEqual(res_csv, {"ok": True, "path": str(csv_path), "rows": 2})
        self.assertTrue(csv_path.is_file())
        with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), 2)
        tk_row = next(r for r in rows if r["profile_id"] == "p1")
        self.assertEqual(tk_row["followers"], "1200")
        self.assertEqual(tk_row["delta_followers"], "200")
        self.assertEqual(tk_row["delta_views"], "5000")

        # XLSX export (filtered by platform)
        xlsx_path = self.tmp_dir / "reports" / "tiktok_only.xlsx"
        res_xlsx = self.store.export_report(xlsx_path, platform="TikTok")
        self.assertEqual(res_xlsx, {"ok": True, "path": str(xlsx_path), "rows": 1})
        self.assertTrue(xlsx_path.is_file())
        parsed_xlsx = xlsx_lite.read_dicts(xlsx_path)
        self.assertEqual(len(parsed_xlsx), 1)
        self.assertEqual(parsed_xlsx[0]["profile_name"], "Kênh TikTok 1")
        self.assertEqual(parsed_xlsx[0]["platform"], "TikTok")
        self.assertEqual(parsed_xlsx[0]["delta_likes"], "400")


class TestExtractMetricsFromText(unittest.TestCase):
    def test_tiktok_studio_english(self) -> None:
        text = """
        TikTok Studio
        Key metrics (Last 7 days)
        Video views
        125.4K
        Profile views
        3.2K
        Likes
        18.9K
        Followers
        4,560
        Posts
        42
        """
        metrics = analytics_core.extract_metrics_from_text("TikTok Studio", text)
        self.assertEqual(
            metrics,
            {"followers": 4560, "views": 125400, "likes": 18900, "videos": 42},
        )

    def test_tiktok_studio_vietnamese(self) -> None:
        text = """
        TikTok Studio
        Lượt xem video
        1,5 Tr
        Lượt thích
        45,2 N
        Người theo dõi
        12,3 nghìn
        Bài đăng
        68
        """
        metrics = analytics_core.extract_metrics_from_text("TikTok", text)
        self.assertEqual(
            metrics,
            {"followers": 12300, "views": 1_500_000, "likes": 45200, "videos": 68},
        )

    def test_youtube_studio_english_and_vietnamese(self) -> None:
        en_text = """
        Channel dashboard
        Channel analytics
        Current subscribers
        24,850
        Summary (Last 28 days)
        Views (Last 28 days)
        1.2M
        Likes: 38.5K
        Videos: 112
        """
        self.assertEqual(
            analytics_core.extract_metrics_from_text("YouTube Studio", en_text),
            {"followers": 24850, "views": 1_200_000, "likes": 38500, "videos": 112},
        )

        vn_text = """
        Trang tổng quan của kênh
        Số người đăng ký hiện tại
        1,2 N
        Lượt xem
        89,5 N
        Lượt thích
        4,1 N
        Video đã tải lên
        27
        """
        self.assertEqual(
            analytics_core.extract_metrics_from_text("YouTube", vn_text),
            {"followers": 1200, "views": 89500, "likes": 4100, "videos": 27},
        )

    def test_facebook_samples(self) -> None:
        vn_text = """
        Cửa Hàng Gia Dụng Pro
        12,5 N người theo dõi · 3,4 N lượt thích
        Bảng điều khiển chuyên nghiệp
        Lượt tiếp cận
        1,2 triệu
        24 thước phim
        """
        self.assertEqual(
            analytics_core.extract_metrics_from_text("Facebook", vn_text),
            {"followers": 12500, "views": 1_200_000, "likes": 3400, "videos": 24},
        )

        en_text = """
        Creator Page
        8.4K followers • 6.1K likes
        Post reach
        92.3K
        Videos: 19
        """
        self.assertEqual(
            analytics_core.extract_metrics_from_text("Facebook", en_text),
            {"followers": 8400, "views": 92300, "likes": 6100, "videos": 19},
        )

    def test_empty_text(self) -> None:
        self.assertEqual(
            analytics_core.extract_metrics_from_text("TikTok", ""),
            {"followers": None, "views": None, "likes": None, "videos": None},
        )


class TestCollectChannelMetricsViaCDP(unittest.TestCase):
    def test_missing_endpoint_raises(self) -> None:
        with self.assertRaises(ValueError):
            analytics_core.collect_channel_metrics_via_cdp(
                profile={"id": "p1", "name": "Demo"},
                platform="TikTok",
            )

    def test_unsupported_platform_raises(self) -> None:
        with self.assertRaises(ValueError):
            analytics_core.collect_channel_metrics_via_cdp(
                profile={"id": "p1", "name": "Demo"},
                platform="Pinterest",
                debug_port=9222,
            )

    def test_cdp_collection_flow_mocked(self) -> None:
        fake_page = MagicMock()
        fake_page.url = "https://studio.youtube.com/channel/UC123"
        fake_page.evaluate.return_value = "Current subscribers\n15.2K\nViews\n2.1M\nLikes\n50K\nVideos\n64"

        fake_ctx = MagicMock()
        fake_ctx.new_page.return_value = fake_page

        fake_browser = MagicMock()
        fake_browser.contexts = [fake_ctx]

        fake_pw = MagicMock()
        fake_pw.chromium.connect_over_cdp.return_value = fake_browser

        fake_cm = MagicMock()
        fake_cm.__enter__.return_value = fake_pw
        fake_cm.__exit__.return_value = False

        fake_sync_api = types.ModuleType("playwright.sync_api")
        fake_sync_api.sync_playwright = MagicMock(return_value=fake_cm)
        fake_playwright_pkg = types.ModuleType("playwright")
        fake_playwright_pkg.sync_api = fake_sync_api

        with (
            patch.dict(
                sys.modules,
                {"playwright": fake_playwright_pkg, "playwright.sync_api": fake_sync_api},
            ),
            patch(
                "analytics_core.creator_ops.check_page_health_playwright",
                return_value={"status": "Live", "reason": "Hoạt động bình thường"},
            ) as mock_health,
        ):
            result = analytics_core.collect_channel_metrics_via_cdp(
                profile={"id": "p-yt", "name": "YT Pro"},
                platform="YouTube Studio",
                debug_port=9333,
                timeout_ms=15000,
            )

        fake_pw.chromium.connect_over_cdp.assert_called_once_with("http://127.0.0.1:9333")
        fake_page.goto.assert_called_once_with(
            "https://studio.youtube.com/",
            wait_until="domcontentloaded",
            timeout=15000,
        )
        mock_health.assert_called_once_with(fake_page, platform="YouTube")
        fake_page.close.assert_called_once()

        self.assertTrue(result["ok"])
        self.assertEqual(result["profile_id"], "p-yt")
        self.assertEqual(result["profile_name"], "YT Pro")
        self.assertEqual(result["platform"], "YouTube")
        self.assertEqual(result["health_status"], "Live")
        self.assertEqual(result["followers"], 15200)
        self.assertEqual(result["views"], 2_100_000)
        self.assertEqual(result["likes"], 50000)
        self.assertEqual(result["videos"], 64)


if __name__ == "__main__":
    unittest.main()
