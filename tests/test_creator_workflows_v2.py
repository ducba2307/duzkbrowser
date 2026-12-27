"""Tests for WP1 (Creator/Affiliate Workflows, Clipper Sync & Multi-Channel Insights)."""

from __future__ import annotations

from datetime import datetime, timedelta
import gc
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import MagicMock, patch

import account_discovery as ad
import analytics_core
import content_affiliate as ca
import creator_ops
import dialogs_creator
import manager_core as core
import workflow_core


EXT_DIR = Path(__file__).resolve().parent.parent / "extensions" / "affiliate-clipper"
NODE_BIN = shutil.which("node")


def _run_node_script(script: str) -> dict:
    assert NODE_BIN is not None
    proc = subprocess.run(
        [NODE_BIN, "-e", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"Node script failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return json.loads(proc.stdout.strip().splitlines()[-1])


class TestExtensionClipperV2(unittest.TestCase):
    def test_extension_hygiene_and_popup_markup(self) -> None:
        self.assertFalse((EXT_DIR / "page_hook.js").exists())
        manifest = json.loads((EXT_DIR / "manifest.json").read_text(encoding="utf-8"))
        self.assertNotIn("clipboardRead", manifest["permissions"])
        self.assertNotIn("tabs", manifest["permissions"])
        self.assertIn("http://127.0.0.1:19995/*", manifest["host_permissions"])
        for cs in manifest["content_scripts"]:
            self.assertNotEqual(cs.get("world"), "MAIN")

        for js_file in EXT_DIR.glob("*.js"):
            txt = js_file.read_text(encoding="utf-8")
            self.assertNotIn(":8000", txt)
            self.assertNotIn("innerHTML", txt)
            self.assertNotIn("clipboard.readText", txt)
            self.assertNotIn("/api/auto/extension/handshake", txt)
            if NODE_BIN:
                proc = subprocess.run(
                    [NODE_BIN, "--check", str(js_file)],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, f"JS syntax error in {js_file.name}: {proc.stderr}")

        shopee_js = (EXT_DIR / "content_shopee.js").read_text(encoding="utf-8")
        self.assertNotIn("Sản Xuất Ngay", shopee_js)
        self.assertIn("Lưu SP đã tích", shopee_js)

        popup_html = (EXT_DIR / "popup.html").read_text(encoding="utf-8")
        for marker in (
            'id="pairing-pin"',
            'id="pair-pin-btn"',
            'id="pairing-json"',
            'id="import-pairing-json-btn"',
            'id="tab-hub-btn"',
            'id="view-hub"',
            'id="hub-links-list"',
            "Đã lưu trên Hub",
        ):
            self.assertIn(marker, popup_html)

    @unittest.skipUnless(NODE_BIN, "Node.js required to execute extension JS tests")
    def test_background_pairing_hub_sync_and_full_clip_payload(self) -> None:
        bg_path = (EXT_DIR / "background.js").as_posix()
        script = f"""
const fs = require('fs');
const vm = require('vm');
const listeners = [];
const storageData = {{}};
const fetchCalls = [];

const sandbox = {{
  URL,
  console,
  Promise,
  chrome: {{
    storage: {{
      local: {{
        get: (keys, cb) => {{
          const out = {{}};
          keys.forEach(k => {{ if (k in storageData) out[k] = storageData[k]; }});
          cb(out);
        }},
        set: (obj, cb) => {{
          Object.assign(storageData, obj);
          if (cb) cb();
          return Promise.resolve();
        }}
      }}
    }},
    runtime: {{
      onMessage: {{
        addListener: (fn) => listeners.push(fn)
      }}
    }}
  }},
  fetch: async (url, init) => {{
    fetchCalls.push({{ url, method: (init && init.method) || 'GET', headers: (init && init.headers) || {{}}, body: (init && init.body) || null }});
    if (url.endsWith('/api/v2/affiliate/pair')) {{
      return {{
        ok: true,
        status: 200,
        json: async () => ({{ ok: true, hubUrl: 'http://127.0.0.1:19995', extensionToken: 'tok-pin-123' }})
      }};
    }}
    if (url.endsWith('/api/v2/health')) {{
      return {{ ok: true, status: 200, json: async () => ({{ ok: true, active_profiles: 2 }}) }};
    }}
    if (url.indexOf('/api/v2/affiliate/links') !== -1) {{
      return {{
        ok: true,
        status: 200,
        json: async () => ({{ ok: true, links: [{{ id: 'l1', name: 'Offer 1', network: 'Shopee', base_url: 'https://shope.ee/1' }}] }})
      }};
    }}
    if (url.endsWith('/api/v2/affiliate/clip')) {{
      return {{ ok: true, status: 201, json: async () => ({{ ok: true, id: 'c1' }}) }};
    }}
    return {{ ok: false, status: 404, json: async () => ({{ ok: false }}) }};
  }}
}};

vm.runInNewContext(fs.readFileSync({json.dumps(bg_path)}, 'utf8'), sandbox);

function dispatch(msg) {{
  return new Promise((resolve) => {{
    listeners[0](msg, {{}}, resolve);
  }});
}}

(async () => {{
  const badPin = await dispatch({{ type: 'EXT_PAIR_WITH_PIN', pin: '12ab' }});
  const pairRes = await dispatch({{ type: 'EXT_PAIR_WITH_PIN', pin: '482910', hubUrl: 'http://127.0.0.1:19995' }});
  const storedAfterPin = Object.assign({{}}, storageData.ac_settings);
  const linksRes = await dispatch({{ type: 'EXT_FETCH_HUB_LINKS' }});
  const clipRes = await dispatch({{
    type: 'EXT_INGEST_ITEMS',
    mode: 'create_job',
    items: [{{
      external_id: 'sp-999',
      shop_id: 's-1',
      title: 'Nồi chiên không dầu 5L',
      platform: 'tiktok_shop',
      niche_id: 'kitchen_gadgets',
      template_id: 'tpl_ugc_handheld_review',
      price: 890000,
      commission_rate: 0.12,
      sales_volume: 1500,
      image_urls: ['https://img.example.com/1.jpg'],
      video_urls: ['https://vid.example.com/1.mp4'],
      product_facts: ['Dung tích: 5L', 'Bảo hành: 12 tháng'],
      product_url: 'https://shop.tiktok.com/view/product/999',
      short_link: 'https://vt.tiktok.com/ZS999/'
    }}]
  }});
  const badJson = await dispatch({{ type: 'EXT_IMPORT_PAIRING_JSON', rawJson: JSON.stringify({{ hubUrl: 'https://evil.com', extensionToken: 'x' }}) }});
  const okJson = await dispatch({{ type: 'EXT_IMPORT_PAIRING_JSON', rawJson: JSON.stringify({{ hubUrl: 'http://localhost:19995', extensionToken: 'tok-json-456', subId: 'sub_abc' }}) }});

  console.log(JSON.stringify({{
    badPinOk: badPin.ok,
    pairResOk: pairRes.ok,
    storedAfterPin,
    linksCount: linksRes.links.length,
    clipResOk: clipRes.ok,
    badJsonOk: badJson.ok,
    okJsonSettings: okJson.settings,
    fetchCalls
  }}));
}})();
"""
        out = _run_node_script(script)
        self.assertFalse(out["badPinOk"])
        self.assertTrue(out["pairResOk"])
        self.assertEqual(out["storedAfterPin"]["hubUrl"], "http://127.0.0.1:19995")
        self.assertEqual(out["storedAfterPin"]["extensionToken"], "tok-pin-123")
        self.assertEqual(out["linksCount"], 1)
        self.assertTrue(out["clipResOk"])
        self.assertFalse(out["badJsonOk"])
        self.assertEqual(out["okJsonSettings"]["extensionToken"], "tok-json-456")
        self.assertEqual(out["okJsonSettings"]["subId"], "sub_abc")

        clip_call = next(c for c in out["fetchCalls"] if c["url"].endswith("/api/v2/affiliate/clip"))
        sent = json.loads(clip_call["body"])
        self.assertEqual(sent["niche_id"], "kitchen_gadgets")
        self.assertEqual(sent["template_id"], "tpl_ugc_handheld_review")
        self.assertEqual(sent["price"], 890000)
        self.assertEqual(sent["commission_rate"], 0.12)
        self.assertEqual(sent["sales_volume"], 1500)
        self.assertEqual(sent["image_urls"], ["https://img.example.com/1.jpg"])
        self.assertEqual(sent["video_urls"], ["https://vid.example.com/1.mp4"])
        self.assertEqual(sent["product_facts"], ["Dung tích: 5L", "Bảo hành: 12 tháng"])
        self.assertEqual(sent["external_id"], "sp-999")
        self.assertEqual(sent["network"], "TikTok Shop")

    @unittest.skipUnless(NODE_BIN, "Node.js required to execute content script test")
    def test_content_lazada_tiktok_floating_bar_and_offer_scraper(self) -> None:
        niche_path = (EXT_DIR / "niche_matcher.js").as_posix()
        lt_path = (EXT_DIR / "content_lazada_tiktok.js").as_posix()
        script = f"""
const fs = require('fs');
const vm = require('vm');

function makeNode(tag, text, attrs) {{
  const children = [];
  const node = {{
    tagName: tag.toUpperCase(),
    textContent: text || '',
    innerText: text || '',
    attributes: Object.assign({{}}, attrs || {{}}),
    dataset: {{}},
    style: {{}},
    children,
    className: (attrs && attrs.className) || '',
    id: (attrs && attrs.id) || '',
    parentElement: null,
    appendChild(child) {{ child.parentElement = this; children.push(child); return child; }},
    setAttribute(k, v) {{ this.attributes[k] = String(v); if (k === 'id') this.id = String(v); }},
    getAttribute(k) {{ return this.attributes[k] || null; }},
    addEventListener() {{}},
    closest() {{ return null; }},
    querySelector(sel) {{
      if (sel.indexOf('a[href') !== -1) return this._link || null;
      if (sel.indexOf('title') !== -1) return this._titleEl || null;
      return null;
    }},
    querySelectorAll(sel) {{
      if (sel === 'img') return this._imgs || [];
      if (sel.indexOf('input') !== -1) return [];
      return [];
    }}
  }};
  return node;
}}

const offerCard = makeNode('div', 'Tai nghe Bluetooth Chống Ồn\\n₫350.000\\nHoa hồng 15%\\n1.2k đã bán', {{ className: 'offer-card' }});
offerCard._link = {{ href: 'https://shop.tiktok.com/view/product/777888', getAttribute: () => null }};
offerCard._titleEl = makeNode('h3', 'Tai nghe Bluetooth Chống Ồn');
offerCard._imgs = [{{ currentSrc: 'https://p16-sign.tiktokcdn.com/prod1.jpg', src: 'https://p16-sign.tiktokcdn.com/prod1.jpg', complete: true, naturalWidth: 300, naturalHeight: 300, getAttribute: () => null }}];

const byId = {{}};
const body = makeNode('body', '');
body.appendChild = (c) => {{
  c.parentElement = body;
  body.children.push(c);
  if (c.id) byId[c.id] = c;
  (function reg(n) {{
    if (n.id) byId[n.id] = n;
    (n.children || []).forEach(reg);
  }})(c);
  return c;
}};

const docListeners = {{}};
const msgListeners = [];
const document = {{
  readyState: 'complete',
  title: 'TikTok Shop Affiliate',
  body,
  createElement: (tag) => makeNode(tag, ''),
  createTextNode: (t) => makeNode('#text', t),
  getElementById: (id) => byId[id] || null,
  querySelector: () => null,
  querySelectorAll: (sel) => {{
    if (sel.indexOf('offer-card') !== -1) return [offerCard];
    if (sel === '[data-ac-item-id]') return offerCard.dataset.acItemId ? [offerCard] : [];
    return [];
  }},
  addEventListener: (ev, fn) => {{ docListeners[ev] = fn; }}
}};

const sandbox = {{
  window: {{
    location: {{ hostname: 'affiliate.tiktok.com', pathname: '/marketplace', href: 'https://affiliate.tiktok.com/marketplace' }}
  }},
  document,
  MutationObserver: class {{ observe() {{}} }},
  chrome: {{
    storage: {{ local: {{ set: () => Promise.resolve() }} }},
    runtime: {{ onMessage: {{ addListener: (fn) => msgListeners.push(fn) }} }}
  }},
  setTimeout,
  clearTimeout,
  console
}};
sandbox.window.document = document;
sandbox.globalThis = sandbox;

vm.runInNewContext(fs.readFileSync({json.dumps(niche_path)}, 'utf8'), sandbox);
vm.runInNewContext(fs.readFileSync({json.dumps(lt_path)}, 'utf8'), sandbox);

let scanResp = null;
msgListeners[0]({{ type: 'CLIPPER_SCAN_PAGE' }}, {{}}, (r) => {{ scanResp = r; }});
console.log(JSON.stringify({{
  hasFloatingBar: !!byId['ac-floating-bar'],
  hasScanBtn: !!byId['ac-lt-scan-btn'],
  hasSaveBtn: !!byId['ac-lt-save-btn'],
  scanResp
}}));
"""
        out = _run_node_script(script)
        self.assertTrue(out["hasFloatingBar"])
        self.assertTrue(out["hasScanBtn"])
        self.assertTrue(out["hasSaveBtn"])
        self.assertTrue(out["scanResp"]["ok"])
        self.assertEqual(out["scanResp"]["pageType"], "offer_grid")
        item = out["scanResp"]["items"][0]
        self.assertEqual(item["external_id"], "777888")
        self.assertEqual(item["price"], 350000)
        self.assertEqual(item["commission_rate"], 0.15)
        self.assertEqual(item["sales_volume"], 1200)
        self.assertEqual(item["niche_id"], "tech_electronics")


class TestContentAffiliateMetadata(unittest.TestCase):
    def test_content_and_affiliate_stores_persist_metadata_with_default_empty_dict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cstore = ca.ContentStore(root / "contents.json")
            astore = ca.AffiliateLinkStore(root / "affiliate_links.json")

            c_plain = cstore.upsert({"title": "Plain Template"})
            self.assertEqual(c_plain["metadata"], {})

            meta = {
                "niche_id": "kitchen_gadgets",
                "template_id": "tpl_ugc_handheld_review",
                "price": 250000,
                "commission_rate": 0.1,
                "sales_volume": 4200,
                "image_urls": ["https://img.example.com/a.jpg"],
                "video_urls": ["https://vid.example.com/a.mp4"],
                "product_facts": ["Chất liệu: Inox 304"],
                "external_id": "12345678",
            }
            c_rich = cstore.upsert({"title": "Rich Template", "platform": "TikTok", "metadata": meta})
            a_rich = astore.upsert(
                {
                    "name": "Inox Pan",
                    "network": "Shopee",
                    "base_url": "https://shopee.vn/product/1/12345678",
                    "metadata": meta,
                }
            )
            a_plain = astore.upsert({"name": "Plain Offer", "base_url": "https://example.com/o"})
            self.assertEqual(a_plain["metadata"], {})

            # Deep copy protection
            c_rich["metadata"]["price"] = 1
            self.assertEqual(cstore.get(c_rich["id"])["metadata"]["price"], 250000)

            # Partial update without metadata keeps metadata intact
            c_updated = cstore.upsert({"id": c_rich["id"], "notes": "Updated note"})
            self.assertEqual(c_updated["metadata"]["external_id"], "12345678")

            # Reload from disk
            cstore_reloaded = ca.ContentStore(root / "contents.json")
            astore_reloaded = ca.AffiliateLinkStore(root / "affiliate_links.json")
            self.assertEqual(cstore_reloaded.get(c_rich["id"])["metadata"]["sales_volume"], 4200)
            self.assertEqual(astore_reloaded.get(a_rich["id"])["metadata"]["niche_id"], "kitchen_gadgets")

            with self.assertRaises(ValueError):
                cstore.upsert({"title": "Bad Meta", "metadata": ["not", "a", "dict"]})
            with self.assertRaises(ValueError):
                astore.upsert({"name": "Bad Link Meta", "base_url": "https://example.com", "metadata": "bad"})


class TestAccountDiscoverySellerHandles(unittest.TestCase):
    def test_extracts_shopee_affiliate_seller_and_tiktok_studio_shop_handles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "p_seller"
            default_dir = root / "Default"
            net_dir = default_dir / "Network"
            net_dir.mkdir(parents=True)

            con_c = sqlite3.connect(str(net_dir / "Cookies"))
            con_c.execute("CREATE TABLE cookies (host_key TEXT, name TEXT, value TEXT, encrypted_value BLOB)")
            con_c.executemany(
                "INSERT INTO cookies VALUES (?, ?, ?, ?)",
                [
                    (".shopee.vn", "SPC_U", "", b"enc_spc"),
                    (".tiktok.com", "sessionid", "", b"enc_tt"),
                ],
            )
            con_c.commit()
            con_c.close()

            con_h = sqlite3.connect(str(default_dir / "History"))
            con_h.execute("CREATE TABLE urls (url TEXT, title TEXT, visit_count INTEGER, last_visit_time INTEGER)")
            con_h.executemany(
                "INSERT INTO urls VALUES (?, ?, ?, ?)",
                [
                    ("https://www.tiktok.com/tiktokstudio", "@studio_creator_vn | TikTok Studio", 6, 300),
                    ("https://seller-vn.tiktok.com/homepage", "Gia Dụng Pro Mall - TikTok Shop Seller Center", 4, 250),
                    ("https://affiliate.shopee.vn/dashboard", "Shopee Affiliate - @aff_hangxinh", 5, 220),
                    ("https://banhang.shopee.vn/portal/sale", "Shop: HangXinhOfficial | Kênh Người Bán", 2, 200),
                    # Generic / public pages should NOT pollute handles
                    ("https://www.tiktok.com/tiktokstudio/upload", "TikTok Studio", 10, 190),
                    ("https://shop.tiktok.com/view/product/12345", "Áo thun nam cotton giá rẻ - TikTok Shop", 9, 180),
                ],
            )
            con_h.commit()
            con_h.close()

            res = ad.scan_profile_accounts(root, profile={"name": "Seller Profile"})
            acc = res["detected_accounts"]

            self.assertTrue(acc["tiktok"]["logged_in"])
            self.assertEqual(acc["tiktok"]["handle"], "@studio_creator_vn")
            self.assertEqual(acc["tiktok"]["shop_handle"], "Gia Dụng Pro Mall")
            self.assertEqual(acc["tiktok"]["identifier"], "@studio_creator_vn")

            self.assertTrue(acc["shopee"]["logged_in"])
            self.assertEqual(acc["shopee"]["handle"], "@aff_hangxinh")
            self.assertEqual(acc["shopee"]["identifier"], "@aff_hangxinh")

            self.assertIn("TT: @studio_creator_vn", res["detected_summary"])
            self.assertIn("SP: @aff_hangxinh", res["detected_summary"])
            self.assertIn("gia dụng pro mall", res["detected_searchable"])
            self.assertIn("@aff_hangxinh", res["detected_searchable"])


class TestAnalyticsBatchAndInsights(unittest.TestCase):
    def test_collect_batch_channel_metrics_isolation_stop_and_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = analytics_core.ChannelMetricsStore(Path(tmp) / "metrics.json")
            profiles = [
                {"id": "p1", "name": "TT 01", "platform": "TikTok"},
                {"id": "p2", "name": "YT 01", "platform": "YouTube"},
                {"id": "p3", "name": "FB Fail", "platform": "Facebook"},
                {"id": "p4", "name": "Shopee Skip", "platform": "Shopee"},
            ]
            progress_events: list[dict] = []

            def fake_collector(*, profile: dict, platform: str, debug_port=None, ws_endpoint=None, timeout_ms=30000) -> dict:
                if profile["id"] == "p3":
                    raise RuntimeError("CDP connection dropped")
                return {
                    "ok": True,
                    "timestamp": "2026-12-25T10:00:00",
                    "profile_id": profile["id"],
                    "profile_name": profile["name"],
                    "platform": platform,
                    "url": analytics_core.CHANNEL_STUDIO_URLS[platform],
                    "followers": 2000 if profile["id"] == "p1" else 5000,
                    "views": 30000 if profile["id"] == "p1" else 80000,
                    "likes": 1500,
                    "videos": 20,
                    "health_status": "Live",
                    "raw_metrics": {"source": "mock"},
                }

            res = analytics_core.collect_batch_channel_metrics(
                profiles,
                store=store,
                collector_fn=fake_collector,
                endpoint_resolver=lambda p: (9222, None),
                max_concurrent=2,
                on_progress=progress_events.append,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["total"], 4)
            self.assertEqual(res["ok_count"], 2)
            self.assertEqual(res["failed_count"], 1)
            self.assertEqual(res["skipped_count"], 1)
            self.assertEqual(len(res["snapshots"]), 2)
            self.assertEqual(len(store.list_snapshots()), 2)
            self.assertEqual(len(progress_events), 4)

            # Stop event skips all targets cleanly
            stop_ev = threading.Event()
            stop_ev.set()
            stopped = analytics_core.collect_batch_channel_metrics(
                profiles[:2],
                collector_fn=fake_collector,
                stop_event=stop_ev,
            )
            self.assertEqual(stopped["skipped_count"], 2)
            self.assertEqual(stopped["ok_count"], 0)

    def test_compute_channel_insights_totals_engagement_movers_and_all_alerts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = analytics_core.ChannelMetricsStore(Path(tmp) / "metrics.json")
            now = datetime(2026, 12, 25, 12, 0, 0)

            # p1: follower_drop (1000 -> 850, -15%) + view_spike (10000 -> 35000, +25000 / 3.5x)
            store.record_snapshot(
                profile_id="p1",
                profile_name="TT Mover",
                platform="TikTok",
                followers=1000,
                views=10000,
                likes=1000,
                videos=10,
                health_status="Live",
                timestamp=(now - timedelta(hours=10)).isoformat(timespec="seconds"),
            )
            store.record_snapshot(
                profile_id="p1",
                profile_name="TT Mover",
                platform="TikTok",
                followers=850,
                views=35000,
                likes=3500,
                videos=12,
                health_status="Live",
                timestamp=(now - timedelta(hours=1)).isoformat(timespec="seconds"),
            )

            # p2: checkpoint_or_die + stale_metrics (72h old)
            store.record_snapshot(
                profile_id="p2",
                profile_name="FB Risk",
                platform="Facebook",
                followers=2000,
                views=20000,
                likes=1000,
                videos=15,
                health_status="Checkpoint",
                timestamp=(now - timedelta(hours=72)).isoformat(timespec="seconds"),
            )

            profiles = [
                {"id": "p1", "name": "TT Mover", "platform": "TikTok", "account_status": "Live"},
                {"id": "p2", "name": "FB Risk", "platform": "Facebook", "account_status": "Checkpoint"},
                {"id": "p3", "name": "YT Dead", "platform": "YouTube", "account_status": "Die"},
            ]

            insights = analytics_core.compute_channel_insights(store, profiles=profiles, now=now, stale_hours=48.0)
            self.assertTrue(insights["ok"])
            self.assertEqual(insights["totals"]["channels_count"], 2)
            self.assertEqual(insights["totals"]["followers"], 2850)
            self.assertEqual(insights["totals"]["views"], 55000)
            self.assertEqual(insights["totals"]["likes"], 4500)
            self.assertAlmostEqual(insights["totals"]["engagement_rate"], round((4500 / 55000) * 100.0, 2))

            self.assertEqual(insights["movers"]["views_up"][0]["profile_id"], "p1")
            self.assertEqual(insights["movers"]["followers_down"][0]["profile_id"], "p1")
            self.assertEqual(insights["engagement_rates"][0]["profile_id"], "p1")
            self.assertEqual(insights["engagement_rates"][0]["engagement_rate"], 10.0)

            alert_types = {a["type"] for a in insights["alerts"]}
            self.assertEqual(
                alert_types,
                {"follower_drop", "view_spike", "checkpoint_or_die", "stale_metrics"},
            )
            self.assertEqual(insights["alert_counts"]["checkpoint_or_die"], 2)
            self.assertEqual(insights["alert_counts"]["stale_metrics"], 1)
            self.assertEqual(insights["alert_counts"]["follower_drop"], 1)
            self.assertEqual(insights["alert_counts"]["view_spike"], 1)


class TestCreatorDialogsV2(unittest.TestCase):
    def setUp(self) -> None:
        try:
            self.root = tk.Tk()
            self.root.withdraw()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")

    def tearDown(self) -> None:
        gc.collect()
        if getattr(self, "root", None) is not None:
            try:
                self.root.destroy()
            except tk.TclError:
                pass
            self.root = None  # type: ignore[assignment]
        gc.collect()

    def test_content_affiliate_dialog_pickers_checklist_refresh_and_batch_insights(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root_dir = Path(tmp)
            profiles = [
                {"id": "p1", "name": "Nick 01", "platform": "TikTok", "account_status": "Live"},
                {"id": "p2", "name": "Nick 02", "platform": "Facebook", "account_status": "Live"},
                {"id": "p3", "name": "Nick 03", "platform": "YouTube", "account_status": "Checkpoint"},
            ]
            with patch.object(core, "DATA_ROOT", root_dir):
                # Seed an initial analytics snapshot showing checkpoint & view spike
                mstore = analytics_core.ChannelMetricsStore(root_dir / "channel_metrics.json")
                mstore.record_snapshot(
                    profile_id="p1",
                    profile_name="Nick 01",
                    platform="TikTok",
                    followers=1000,
                    views=10000,
                    likes=500,
                    videos=10,
                    timestamp="2026-12-24T10:00:00",
                )
                mstore.record_snapshot(
                    profile_id="p1",
                    profile_name="Nick 01",
                    platform="TikTok",
                    followers=1200,
                    views=25000,
                    likes=2000,
                    videos=12,
                    timestamp="2026-12-25T10:00:00",
                )

                dlg = dialogs_creator.ContentAffiliateDialog(self.root, profiles)
                try:
                    # Existing Wave 4 hooks intact
                    self.assertTrue(hasattr(dlg, "_download_ytdlp_media"))
                    self.assertTrue(hasattr(dlg, "camp_cooldown_var"))
                    self.assertTrue(hasattr(dlg, "camp_daily_limit_var"))

                    # Insights bar populated
                    self.assertIn("25,000", dlg.analytics_insights_var.get())
                    self.assertIn("Checkpoint/Die=1", dlg.analytics_alerts_var.get())

                    # External store write -> focus/refresh auto-reloads stores & pickers
                    ext_content = ca.ContentStore(root_dir / "contents.json").upsert(
                        {
                            "title": "Review Tai Nghe Hot",
                            "platform": "TikTok",
                            "caption_template": "{Siêu phẩm|Đỉnh cao} {{affiliate_url}}",
                            "hashtags": "#review #tiktokshop",
                        }
                    )
                    ext_link = ca.AffiliateLinkStore(root_dir / "affiliate_links.json").upsert(
                        {
                            "name": "Tai Nghe Bluetooth Pro",
                            "network": "TikTok Shop",
                            "base_url": "https://shop.tiktok.com/view/product/1001",
                        }
                    )
                    # Force distinct mtime_ns on Windows if same filesystem tick
                    time.sleep(0.02)
                    reloaded = dlg._reload_all_stores(force=True)
                    self.assertTrue(reloaded)

                    # Pickers in Tab 3 and Tab 4 populated and apply cleanly
                    self.assertEqual(len(dlg.pub_content_picker["values"]), 1)
                    self.assertEqual(len(dlg.pub_link_picker["values"]), 1)
                    dlg._apply_pub_content_picker(ext_content["id"])
                    dlg._apply_pub_link_picker(ext_link["id"])
                    self.assertEqual(dlg.pub_title_var.get(), "Review Tai Nghe Hot")
                    self.assertEqual(dlg.pub_platform_var.get(), "TikTok Studio")
                    self.assertEqual(dlg.pub_aff_url_var.get(), "https://shop.tiktok.com/view/product/1001")
                    self.assertIn("#review #tiktokshop", dlg.pub_hashtags_var.get())

                    dlg._apply_camp_content_picker(ext_content["id"])
                    dlg._apply_camp_link_picker(ext_link["id"])
                    self.assertEqual(dlg.camp_platform_var.get(), "TikTok")
                    self.assertEqual(dlg.camp_aff_url_var if hasattr(dlg, "camp_aff_url_var") else dlg.camp_aff_var.get(), "https://shop.tiktok.com/view/product/1001")

                    # Profile checklist saved in _save_campaign() & respected by CampaignLedger
                    dlg._set_campaign_profile_ids(["p1"])
                    dlg.camp_name_var.set("Camp Selected Only")
                    dlg.camp_cooldown_var.set("45")
                    dlg.camp_daily_limit_var.set("5")
                    dlg.camp_urls_text.insert("1.0", "https://tiktok.com/@a/video/1")
                    saved = dlg._save_campaign()
                    self.assertIsNotNone(saved)
                    assert saved is not None
                    self.assertEqual(saved["profile_ids"], ["p1"])

                    plan = dlg.campaign_ledger.plan_tasks(saved, profiles)
                    self.assertEqual([t["profile_id"] for t in plan["tasks"]], ["p1"])

                    # Batch collect in Tab 5 (exclude Checkpoint p3 -> p1 & p2)
                    targets = dlg._build_batch_analytics_targets()
                    self.assertEqual([t["profile"]["id"] for t in targets], ["p1", "p2"])

                    def fake_cdp_collect(*, profile, platform, debug_port=None, ws_endpoint=None, timeout_ms=30000):
                        return {
                            "ok": True,
                            "timestamp": "2026-12-25T11:30:00",
                            "profile_id": profile["id"],
                            "profile_name": profile["name"],
                            "platform": platform,
                            "url": analytics_core.CHANNEL_STUDIO_URLS[platform],
                            "followers": 3000,
                            "views": 40000,
                            "likes": 2500,
                            "videos": 15,
                            "health_status": "Live",
                            "raw_metrics": {"source": "mock"},
                        }

                    with (
                        patch.object(dlg, "_ensure_profile_cdp", return_value=(9222, None)),
                        patch.object(analytics_core, "collect_channel_metrics_via_cdp", side_effect=fake_cdp_collect),
                    ):
                        dlg._collect_batch_channel_metrics()
                        if dlg._analytics_thread is not None:
                            dlg._analytics_thread.join(timeout=5.0)
                        deadline = time.time() + 3.0
                        while dlg._analytics_collecting and time.time() < deadline:
                            dlg.update()
                            time.sleep(0.02)
                        dlg.update()

                    self.assertFalse(dlg._analytics_collecting)
                    self.assertEqual(len(dlg.metrics_store.summarize_channels()), 2)
                finally:
                    dlg._on_close()
                    del dlg
                    gc.collect()

    def test_warmup_queue_dialog_includes_cookie_robot_presets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root_dir = Path(tmp)
            with patch.object(core, "DATA_ROOT", root_dir):
                pstore = core.ProfileStore(root_dir / "profiles.json")
                pstore.upsert({"name": "New Account 01", "platform": "Khác", "account_status": "Chưa đăng nhập"})
                xstore = core.ProxyStore(root_dir / "proxies.json")

                dlg = dialogs_creator.WarmupQueueDialog(self.root, pstore, xstore)
                try:
                    expected_cookie_presets = [
                        p
                        for p in workflow_core.builtin_presets()
                        if "cookie-robot-" in str(p.get("id") or "").lower()
                    ]
                    self.assertGreaterEqual(len(expected_cookie_presets), 2)
                    self.assertEqual(
                        {p["id"] for p in dlg.cookie_robot_presets},
                        {p["id"] for p in expected_cookie_presets},
                    )
                    dropdown_values = list(dlg.preset_box["values"])
                    for cp in expected_cookie_presets:
                        self.assertIn(cp["name"], dropdown_values)
                        self.assertIn(cp["name"], dlg._preset_map)

                    dlg._select_cookie_robot_preset()
                    self.assertIn(
                        dlg.preset_var.get(),
                        {cp["name"] for cp in expected_cookie_presets},
                    )
                    self.assertIn("bước", dlg.preset_desc_var.get())
                finally:
                    dlg._on_close()
                    del dlg
                    gc.collect()


if __name__ == "__main__":
    unittest.main()
