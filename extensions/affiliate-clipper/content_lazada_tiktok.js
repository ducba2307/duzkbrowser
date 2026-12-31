(function () {
  "use strict";

  var state = {
    items: [],
    lastScanCount: 0
  };

  function parseVndPrice(rawText) {
    if (rawText == null) return null;
    if (typeof rawText === "number") return isFinite(rawText) && rawText > 0 ? rawText : null;
    var m = String(rawText).match(/(?:₫|đ|vnd)?\s*([\d.,]+)/i);
    if (!m) return null;
    var s = m[1].replace(/[^\d.,]/g, "").trim();
    if (!s) return null;
    if (/^\d{1,3}(\.\d{3})+$/.test(s)) {
      return Number(s.replace(/\./g, ""));
    }
    if (/^\d{1,3}(,\d{3})+$/.test(s)) {
      return Number(s.replace(/,/g, ""));
    }
    var n = Number(s.replace(/[.,]/g, ""));
    return isFinite(n) && n >= 1000 ? n : null;
  }

  function parseCommissionRate(rawText) {
    if (rawText == null) return null;
    if (typeof rawText === "number") {
      return rawText > 1 ? Number((rawText / 100).toFixed(4)) : rawText;
    }
    var m = String(rawText).match(/(\d+(?:[.,]\d+)?)\s*%/);
    if (!m) return null;
    var pct = parseFloat(m[1].replace(",", "."));
    return isFinite(pct) ? Number((pct / 100).toFixed(4)) : null;
  }

  function parseSalesVolume(rawText) {
    if (rawText == null) return null;
    if (typeof rawText === "number") return Math.round(rawText);
    var m = String(rawText).toLowerCase().match(/(\d+(?:[.,]\d+)?)\s*(k|tr|m)?\s*\+?\s*(?:đã\s*bán|lượt\s*bán|sold)/i);
    if (!m) return null;
    var base = parseFloat(m[1].replace(",", "."));
    if (!isFinite(base)) return null;
    if (m[2] === "k") return Math.round(base * 1000);
    if (m[2] === "tr" || m[2] === "m") return Math.round(base * 1000000);
    return Math.round(base);
  }

  function hashTitleFallback(text) {
    var h = 0;
    var s = String(text || "");
    for (var i = 0; i < s.length; i++) {
      h = ((h << 5) - h + s.charCodeAt(i)) | 0;
    }
    return "lt-" + Math.abs(h);
  }

  // Chữ trên nút của extension, bỏ qua khi đọc tên sản phẩm từ thẻ.
  var OWN_LABELS = ["Lưu vào kho", "Đang lưu", "Đã lưu vào kho", "Thử lại"];

  function detectPlatform() {
    var host = (window.location.hostname || "").toLowerCase();
    if (host.indexOf("lazada") !== -1) return "lazada";
    if (host.indexOf("tiktok") !== -1) return "tiktok_shop";
    return "";
  }

  function isOfferPortalPage() {
    var host = (window.location.hostname || "").toLowerCase();
    var path = (window.location.pathname || "").toLowerCase();
    if (host.indexOf("affiliate") !== -1 || host.indexOf("seller") !== -1) return true;
    if (path.indexOf("/marketplace") !== -1 || path.indexOf("/product-list") !== -1 || path.indexOf("/sample") !== -1) return true;
    return false;
  }

  function suggestNiche(title) {
    if (window.AffiliateNicheMatcher && typeof window.AffiliateNicheMatcher.suggestNicheAndTemplate === "function") {
      return window.AffiliateNicheMatcher.suggestNicheAndTemplate(title);
    }
    return { niche_id: "kitchen_gadgets", template_id: "tpl_ugc_handheld_review" };
  }

  function extractExternalId(url, title) {
    var raw = String(url || "");
    var m = raw.match(/-i(\d+)/) || raw.match(/\/product\/(\d+)/) || raw.match(/[?&](?:product_id|item_id|offer_id)=([A-Za-z0-9_-]+)/i);
    if (m) return m[1];
    return hashTitleFallback(title || raw);
  }

  function isValidProductImage(url, imgEl) {
    if (!url || !/^https?:\/\//i.test(url)) return false;
    if (/\.svg(\?|$)/i.test(url)) return false;
    if (/avatar|icon|logo|badge|sprite|placeholder/i.test(url)) return false;
    if (imgEl && imgEl.complete && imgEl.naturalWidth > 0 && (imgEl.naturalWidth < 60 || imgEl.naturalHeight < 60)) {
      return false;
    }
    return true;
  }

  function extractOfferCardItem(card, platform) {
    var text = (card.innerText || card.textContent || "").trim();
    if (!text || text.length < 8) return null;

    var linkEl = card.querySelector("a[href*='/product'], a[href*='lazada.vn'], a[href*='tiktok.com'], a[href]");
    var href = linkEl && linkEl.href ? linkEl.href : "";
    var titleEl = card.querySelector("[class*='title'], [class*='name'], h2, h3, h4, a[title]");
    var title = "";
    if (titleEl) {
      title = (titleEl.getAttribute("title") || titleEl.textContent || "").replace(/\s+/g, " ").trim();
    }
    if (!title) {
      var lines = text.split(/\r?\n/).map(function (s) { return s.trim(); }).filter(Boolean);
      for (var i = 0; i < lines.length; i++) {
        var ln = lines[i];
        if (ln.length >= 8 && ln.indexOf("₫") === -1 && !/^\d+(\.\d+)?%$/.test(ln) && ln.indexOf("Lưu Hub") === -1 && OWN_LABELS.indexOf(ln) === -1) {
          title = ln;
          break;
        }
      }
    }
    if (!title || title.length < 4) return null;

    var priceMatch = text.match(/(?:₫\s*[\d.,]+|[\d.,]+\s*[đ₫])/i);
    var commMatch = text.match(/(?:hoa\s*hồng|commission|comm|rate)[^0-9]{0,16}(\d+(?:[.,]\d+)?\s*%)/i) || text.match(/(\d+(?:[.,]\d+)?\s*%)/);
    var salesMatch = text.match(/([\d.,]+\s*[kmtr]*\+?\s*(?:đã\s*bán|lượt\s*bán|sold))/i);

    var imgs = [];
    card.querySelectorAll("img").forEach(function (imgEl) {
      var src = imgEl.currentSrc || imgEl.src || imgEl.getAttribute("data-src") || "";
      if (isValidProductImage(src, imgEl) && imgs.indexOf(src) === -1) {
        imgs.push(src);
      }
    });

    var shortLink = "";
    var linkInputs = card.querySelectorAll("input[type='text'], textarea");
    for (var li = 0; li < linkInputs.length; li++) {
      var val = String(linkInputs[li].value || "").trim();
      if (/^https?:\/\//i.test(val)) {
        shortLink = val;
        break;
      }
    }

    var suggestion = suggestNiche(title);
    var prodUrl = href || window.location.href.split("#")[0];
    var extId = extractExternalId(prodUrl, title);

    return {
      platform: platform,
      external_id: extId,
      title: title,
      niche_id: suggestion.niche_id,
      template_id: suggestion.template_id,
      price: parseVndPrice(priceMatch ? priceMatch[0] : null),
      commission_rate: parseCommissionRate(commMatch ? commMatch[1] : null),
      sales_volume: parseSalesVolume(salesMatch ? salesMatch[1] : null),
      product_url: prodUrl,
      affiliate_base_url: shortLink || prodUrl,
      short_link: shortLink,
      image_urls: imgs.slice(0, 6),
      video_urls: [],
      product_facts: []
    };
  }

  function scrapeOfferCards(platform) {
    var selectors = [
      "[data-e2e*='product']",
      "[data-tracking*='product']",
      "[class*='product-card']",
      "[class*='ProductCard']",
      "[class*='offer-card']",
      "[class*='goods-item']",
      "tbody tr"
    ];
    var seenNodes = [];
    var seenIds = {};
    var results = [];

    selectors.forEach(function (sel) {
      document.querySelectorAll(sel).forEach(function (node) {
        if (node.closest("#ac-floating-bar")) return;
        if (seenNodes.indexOf(node) !== -1) return;
        seenNodes.push(node);
        var item = extractOfferCardItem(node, platform);
        if (!item) return;
        if (item.price == null && item.commission_rate == null && !item.image_urls.length) return;
        if (seenIds[item.external_id]) return;
        seenIds[item.external_id] = true;
        node.dataset.acItemId = item.external_id;
        results.push(item);
      });
    });

    return results;
  }

  function scanProductDetailPage(platform) {
    var ogTitle = document.querySelector('meta[property="og:title"]');
    var h1 = document.querySelector("h1");
    var title = (h1 && h1.textContent) || (ogTitle && ogTitle.content) || document.title || "";
    title = title.replace(/\s+/g, " ").trim();

    var ogImg = document.querySelector('meta[property="og:image"]');
    var imgs = [];
    if (ogImg && ogImg.content && isValidProductImage(ogImg.content, null)) imgs.push(ogImg.content);
    document.querySelectorAll("img").forEach(function (el) {
      var src = el.currentSrc || el.src || el.getAttribute("data-src") || "";
      if (isValidProductImage(src, el) && (el.naturalWidth >= 180 || imgs.length < 2) && imgs.indexOf(src) === -1) {
        imgs.push(src);
      }
    });

    var vids = [];
    document.querySelectorAll("video source, video[src]").forEach(function (el) {
      var vs = el.src || "";
      if (vs && /^https?:\/\//i.test(vs) && vids.indexOf(vs) === -1) vids.push(vs);
    });

    var bodyTxt = document.body ? document.body.innerText : "";
    var priceMin = null;
    var priceSelectors = [
      ".pdp-price_color_orange",
      ".pdp-product-price span",
      "[data-testid='pdp-price']",
      "[data-e2e='product-price']",
      "[class*='price']"
    ];
    for (var i = 0; i < priceSelectors.length; i++) {
      var el = document.querySelector(priceSelectors[i]);
      if (el && /(?:₫\s*[\d.,]+|[\d.,]+\s*[đ₫])/i.test(el.textContent || "")) {
        priceMin = parseVndPrice(el.textContent);
        if (priceMin && priceMin >= 1000) break;
      }
    }
    if (priceMin == null) {
      var pm = bodyTxt.match(/(?:₫\s*[\d.,]+|[\d.,]+\s*[đ₫])/i);
      if (pm) priceMin = parseVndPrice(pm[0]);
    }

    var commM = bodyTxt.match(/(?:hoa\s*hồng|commission)[^0-9]{0,20}(\d+(?:[.,]\d+)?\s*%)/i);
    var soldM = bodyTxt.match(/([\d.,]+\s*[kmtr]*\+?\s*(?:đã\s*bán|lượt\s*bán|sold))/i);

    var facts = [];
    document.querySelectorAll("ul li, .pdp-mod-specification li").forEach(function (li) {
      if (facts.length >= 10) return;
      var txt = (li.textContent || "").replace(/\s+/g, " ").trim();
      if (txt && txt.length >= 6 && txt.length <= 120 && txt.indexOf(":") !== -1 && facts.indexOf(txt) === -1) {
        facts.push(txt);
      }
    });

    var prodUrl = window.location.href.split("#")[0];
    var cleanTitle = title || ("Sản phẩm " + platform);
    var suggestion = suggestNiche(cleanTitle);

    return [{
      platform: platform,
      external_id: extractExternalId(prodUrl, cleanTitle),
      title: cleanTitle,
      niche_id: suggestion.niche_id,
      template_id: suggestion.template_id,
      price: priceMin,
      commission_rate: parseCommissionRate(commM ? commM[1] : null),
      sales_volume: parseSalesVolume(soldM ? soldM[1] : null),
      product_url: prodUrl,
      affiliate_base_url: prodUrl,
      image_urls: imgs.slice(0, 8),
      video_urls: vids.slice(0, 4),
      product_facts: facts,
      short_link: ""
    }];
  }

  function scanPageItems() {
    var platform = detectPlatform();
    if (!platform) return [];

    var offerItems = isOfferPortalPage() ? scrapeOfferCards(platform) : [];
    if (offerItems.length > 0) {
      state.items = offerItems;
      return offerItems;
    }
    var pdpItems = scanProductDetailPage(platform);
    state.items = pdpItems;
    return pdpItems;
  }

  function updateBarStatus(text, kind) {
    var el = document.getElementById("ac-status-line");
    if (!el) return;
    el.setAttribute("data-kind", kind || "");
    el.textContent = String(text || "");
  }

  // state: "" | busy | error | sent. Biểu tượng và màu nút nằm trong content_style.css.
  function setBtnState(btn, stateName, text) {
    if (!btn) return;
    btn.setAttribute("data-ac-state", stateName);
    btn.classList.toggle("ac-btn-sent", stateName === "sent");
    btn.textContent = text;
  }

  function sendItemsToHub(items, triggerBtn) {
    if (!items || !items.length) {
      updateBarStatus("Không thấy sản phẩm nào trên trang này. Cuộn trang rồi quét lại.", "err");
      return;
    }
    if (triggerBtn && triggerBtn.dataset.acSending === "1") return;
    if (triggerBtn) {
      triggerBtn.dataset.acSending = "1";
      triggerBtn.disabled = true;
      setBtnState(triggerBtn, "busy", "Đang lưu");
    }
    updateBarStatus("Đang lưu " + items.length + " sản phẩm vào DuzkBrowser");
    chrome.runtime.sendMessage({
      type: "EXT_INGEST_ITEMS",
      mode: "create_job",
      items: items
    }, function (resp) {
      if (triggerBtn) {
        triggerBtn.dataset.acSending = "0";
        triggerBtn.disabled = false;
      }
      if (chrome.runtime.lastError || !resp || !resp.ok) {
        setBtnState(triggerBtn, "error", "Thử lại");
        var errMsg = (resp && resp.error) || (chrome.runtime.lastError && chrome.runtime.lastError.message) || "Không kết nối được DuzkBrowser API.";
        updateBarStatus(errMsg, "err");
        return;
      }
      setBtnState(triggerBtn, "sent", "Đã lưu vào kho");
      updateBarStatus("Đã lưu " + (resp.saved_count || items.length) + " sản phẩm vào kho affiliate của DuzkBrowser.", "ok");
    });
  }

  function injectOfferCardButtons(platform) {
    if (!isOfferPortalPage()) return;
    document.querySelectorAll("[data-ac-item-id]").forEach(function (card) {
      if (card.dataset.acCardBtnInjected === "1") return;
      card.dataset.acCardBtnInjected = "1";

      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "ac-btn ac-btn-card";
      btn.textContent = "Lưu vào kho";
      btn.addEventListener("click", function (ev) {
        ev.preventDefault();
        ev.stopPropagation();
        var item = extractOfferCardItem(card, platform);
        if (item) {
          sendItemsToHub([item], btn);
        }
      });
      card.appendChild(btn);
    });
  }

  function _el(tag, attrs, text) {
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        if (k === "className") node.className = attrs[k];
        else node.setAttribute(k, attrs[k]);
      });
    }
    if (text !== undefined) node.textContent = text;
    return node;
  }

  // Khung thanh nổi: tiêu đề, số đếm, nút thu gọn và phần thân.
  function buildBar(title, countId, countText) {
    var bar = _el("div", { id: "ac-floating-bar", role: "region", "aria-label": title });
    var header = _el("div", { className: "ac-bar-header" });
    header.appendChild(_el("span", { className: "ac-bar-title" }, title));
    header.appendChild(_el("span", { id: countId, className: "ac-bar-count" }, countText));
    var toggle = _el("button", { type: "button", className: "ac-bar-toggle" });
    header.appendChild(toggle);
    var body = _el("div", { className: "ac-bar-body" });
    bar.appendChild(header);
    bar.appendChild(body);

    function setCollapsed(on) {
      bar.className = on ? "ac-collapsed" : "";
      toggle.setAttribute("aria-expanded", on ? "false" : "true");
      toggle.setAttribute("aria-label", on ? "Mở rộng" : "Thu gọn");
      toggle.title = on ? "Mở rộng" : "Thu gọn";
    }
    setCollapsed(false);
    if (chrome.storage && chrome.storage.local && chrome.storage.local.get) {
      chrome.storage.local.get(["ac_bar_collapsed"], function (data) {
        if (data && data.ac_bar_collapsed) setCollapsed(true);
      });
    }
    toggle.addEventListener("click", function () {
      var next = bar.className !== "ac-collapsed";
      setCollapsed(next);
      chrome.storage.local.set({ ac_bar_collapsed: next });
    });
    return { bar: bar, body: body };
  }

  function refreshFloatingBarCount() {
    var items = scanPageItems();
    var platform = detectPlatform();
    injectOfferCardButtons(platform);
    var countEl = document.getElementById("ac-lt-count");
    if (countEl) {
      countEl.textContent = items.length + " sản phẩm";
    }
    if (chrome && chrome.storage && chrome.storage.local && chrome.storage.local.set) {
      var stPromise = chrome.storage.local.set({ ac_basket: items });
      if (stPromise && typeof stPromise.catch === "function") {
        stPromise.catch(function () {});
      }
    }
    return items;
  }

  function mountFloatingBar() {
    if (!detectPlatform() || !document.body) return;
    if (document.getElementById("ac-floating-bar")) return;

    var platform = detectPlatform();
    var platformLabel = platform === "tiktok_shop" ? "TikTok Shop" : "Lazada";

    var ui = buildBar("Lưu từ " + platformLabel, "ac-lt-count", "0 sản phẩm");
    var btnRow = _el("div", { className: "ac-filter-row" });
    var scanBtn = _el("button", {
      id: "ac-lt-scan-btn",
      type: "button",
      className: "ac-btn ac-btn-block ac-btn-secondary",
      "data-ac-icon": "scan"
    }, "Quét lại");
    var saveBtn = _el("button", {
      id: "ac-lt-save-btn",
      type: "button",
      className: "ac-btn ac-btn-block"
    }, "Lưu tất cả");
    btnRow.appendChild(scanBtn);
    btnRow.appendChild(saveBtn);
    ui.body.appendChild(btnRow);
    ui.body.appendChild(_el("div", { id: "ac-status-line", className: "ac-bar-status", role: "status" }, "Lưu mọi sản phẩm tìm thấy trên trang vào kho affiliate."));
    document.body.appendChild(ui.bar);

    scanBtn.addEventListener("click", function () {
      var found = refreshFloatingBarCount();
      updateBarStatus("Đã quét được " + found.length + " sản phẩm trên " + platformLabel + ".", "ok");
      setBtnState(saveBtn, "", "Lưu tất cả");
    });

    saveBtn.addEventListener("click", function () {
      var found = refreshFloatingBarCount();
      sendItemsToHub(found, saveBtn);
    });

    refreshFloatingBarCount();
  }

  chrome.runtime.onMessage.addListener(function (msg, _sender, sendResponse) {
    if (msg && msg.type === "CLIPPER_SCAN_PAGE") {
      var items = refreshFloatingBarCount();
      sendResponse({
        ok: items.length > 0,
        pageType: isOfferPortalPage() ? "offer_grid" : "pdp",
        items: items
      });
    }
  });

  function init() {
    mountFloatingBar();
    var debounceTimer = null;
    var observer = new MutationObserver(function () {
      if (debounceTimer) clearTimeout(debounceTimer);
      debounceTimer = setTimeout(function () {
        var plat = detectPlatform();
        if (plat) {
          mountFloatingBar();
          if (isOfferPortalPage()) {
            scrapeOfferCards(plat);
            injectOfferCardButtons(plat);
          }
        }
      }, 450);
    });
    if (document.body) {
      observer.observe(document.body, { childList: true, subtree: true });
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
