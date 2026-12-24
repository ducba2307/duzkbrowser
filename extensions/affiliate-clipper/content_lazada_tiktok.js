(function () {
  "use strict";

  function parseNumber(str) {
    var digits = String(str || "").replace(/[^\d]/g, "");
    return digits ? Number(digits) : null;
  }

  function detectPlatform() {
    var host = (window.location.hostname || "").toLowerCase();
    if (host.indexOf("lazada") !== -1) return "lazada";
    if (host.indexOf("tiktok") !== -1) return "tiktok_shop";
    return "";
  }

  function scanGenericProduct() {
    var platform = detectPlatform();
    if (!platform) return [];

    var ogTitle = document.querySelector('meta[property="og:title"]');
    var h1 = document.querySelector("h1");
    var title = (h1 && h1.textContent) || (ogTitle && ogTitle.content) || document.title || "";
    title = title.replace(/\s+/g, " ").trim();

    var ogImg = document.querySelector('meta[property="og:image"]');
    var imgs = [];
    if (ogImg && ogImg.content) imgs.push(ogImg.content);
    document.querySelectorAll("img").forEach(function (el) {
      var src = el.src || el.getAttribute("data-src") || "";
      if (src && /^https?:\/\//i.test(src) && el.naturalWidth >= 200 && imgs.indexOf(src) === -1) {
        imgs.push(src);
      }
    });

    var priceMin = null;
    var priceSelectors = [
      ".pdp-price_color_orange",
      ".pdp-product-price span",
      "[data-testid='pdp-price']",
      "[class*='price']"
    ];
    for (var i = 0; i < priceSelectors.length; i++) {
      var el = document.querySelector(priceSelectors[i]);
      if (el && /(?:₫\s*[\d.,]+|[\d.,]+\s*[đ₫])/i.test(el.textContent || "")) {
        priceMin = parseNumber(el.textContent);
        if (priceMin && priceMin >= 1000) break;
      }
    }

    var itemMatch = window.location.href.match(/-i(\d+)|\/product\/(\d+)/);
    var externalId = (itemMatch && (itemMatch[1] || itemMatch[2])) || String(Date.now());

    return [{
      platform: platform,
      external_id: externalId,
      title: title || ("Sản phẩm " + platform),
      price: priceMin,
      product_url: window.location.href.split("#")[0],
      image_urls: imgs.slice(0, 6),
      video_urls: [],
      short_link: ""
    }];
  }

  chrome.runtime.onMessage.addListener(function (msg, _sender, sendResponse) {
    if (msg && msg.type === "CLIPPER_SCAN_PAGE") {
      var items = scanGenericProduct();
      sendResponse({ ok: items.length > 0, items: items });
    }
  });
})();
