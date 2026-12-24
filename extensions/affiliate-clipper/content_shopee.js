(function () {
  "use strict";

  var HOOK_SOURCE = "AFFILIATE_CLIPPER_PAGE_HOOK";
  var state = {
    offerMap: {},
    shortlinksByItem: {},
    lastShortlink: null,
    pdpByItem: {},
    reviewByItem: {},
    selectedIds: {},
    filter: {
      minCommPct: 0,
      minSales: 0,
      onlyXtraOrMall: false
    },
    isShopeePdp: location.hostname === "shopee.vn"
  };

  function parseVndPrice(rawText) {
    if (rawText == null) return null;
    if (typeof rawText === "number") return rawText;
    var s = String(rawText).replace(/[^\d.,]/g, "").trim();
    if (!s) return null;
    if (/^\d{1,3}(\.\d{3})+$/.test(s)) {
      return Number(s.replace(/\./g, ""));
    }
    var n = Number(s.replace(/,/g, ""));
    return isFinite(n) && n > 0 ? n : null;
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
    var m = String(rawText).toLowerCase().match(/(\d+(?:[.,]\d+)?)\s*(k|tr|m)?\s*\+?\s*(?:lượt\s*bán|đã\s*bán|sold)?/);
    if (!m) return null;
    var base = parseFloat(m[1].replace(",", "."));
    if (!isFinite(base)) return null;
    if (m[2] === "k") return Math.round(base * 1000);
    if (m[2] === "tr" || m[2] === "m") return Math.round(base * 1000000);
    return Math.round(base);
  }

  function extractIdsFromUrl(url) {
    var m = String(url || "").match(/-i\.(\d+)\.(\d+)/) || String(url || "").match(/\/product\/(\d+)\/(\d+)/);
    if (m) return { shopId: m[1], itemId: m[2] };
    var q = String(url || "").match(/[?&]itemId=(\d+)/i);
    if (q) return { shopId: "", itemId: q[1] };
    return { shopId: "", itemId: "" };
  }

  function hashTitleFallback(text) {
    var h = 0;
    var s = String(text || "");
    for (var i = 0; i < s.length; i++) {
      h = ((h << 5) - h + s.charCodeAt(i)) | 0;
    }
    return "sp-" + Math.abs(h);
  }

  function mergeProductItem(base, extra) {
    var out = Object.assign({}, base || {});
    Object.keys(extra || {}).forEach(function (k) {
      var val = extra[k];
      if (val === undefined || val === null || val === "") return;
      if (Array.isArray(val)) {
        var prev = Array.isArray(out[k]) ? out[k] : [];
        var merged = prev.slice();
        val.forEach(function (v) {
          if (v && merged.indexOf(v) === -1) merged.push(v);
        });
        out[k] = merged;
      } else {
        out[k] = val;
      }
    });
    return out;
  }

  function updateStatusBanner(html, isHtml) {
    var el = document.getElementById("ac-status-line");
    if (!el) return;
    if (isHtml) {
      el.innerHTML = html;
    } else {
      el.textContent = html;
    }
  }

  window.addEventListener("message", function (event) {
    if (event.source !== window || !event.data || event.data.source !== HOOK_SOURCE) return;
    var kind = event.data.kind;
    var payload = event.data.payload;

    if (kind === "AFFILIATE_OFFERS" && Array.isArray(payload)) {
      payload.forEach(function (it) {
        if (!it || !it.external_id) return;
        state.offerMap[it.external_id] = mergeProductItem(state.offerMap[it.external_id], it);
      });
    } else if (kind === "SHORTLINKS" && Array.isArray(payload)) {
      payload.forEach(function (sl) {
        if (!sl || !sl.short_link) return;
        state.lastShortlink = sl;
        if (sl.item_id) {
          state.shortlinksByItem[sl.item_id] = sl.short_link;
          if (state.offerMap[sl.item_id]) {
            state.offerMap[sl.item_id].short_link = sl.short_link;
            state.offerMap[sl.item_id].affiliate_base_url = sl.short_link;
          }
        }
        chrome.runtime.sendMessage({
          type: "EXT_SHORTLINK_CAPTURED",
          shortlink: sl
        }).catch(function () {});
        updateStatusBanner("Đã bắt shortlink: " + sl.short_link);
      });
    } else if (kind === "PDP_DETAIL" && payload && payload.external_id) {
      state.pdpByItem[payload.external_id] = mergeProductItem(state.pdpByItem[payload.external_id], payload);
      refreshShopeePdpBadge();
    } else if (kind === "PDP_REVIEWS" && payload) {
      var rid = payload.external_id || extractIdsFromUrl(location.href).itemId || "current";
      state.reviewByItem[rid] = mergeProductItem(state.reviewByItem[rid], payload);
      refreshShopeePdpBadge();
    }
  });

  // Listen when user clicks "Lấy link" / "Sao chép" inside Shopee modals
  document.addEventListener("click", function (ev) {
    var btn = ev.target && ev.target.closest ? ev.target.closest("button, a") : null;
    if (!btn) return;
    var label = (btn.innerText || "").toLowerCase();
    if (label.indexOf("sao chép") !== -1 || label.indexOf("lấy link") !== -1 || label.indexOf("copy") !== -1) {
      setTimeout(function () {
        if (navigator.clipboard && navigator.clipboard.readText) {
          navigator.clipboard.readText().then(function (clip) {
            var m = String(clip || "").match(/https?:\/\/s\.shopee\.vn\/[A-Za-z0-9_-]+/i);
            if (m) {
              state.lastShortlink = { short_link: m[0], item_id: "" };
              chrome.runtime.sendMessage({
                type: "EXT_SHORTLINK_CAPTURED",
                shortlink: state.lastShortlink
              }).catch(function () {});
              updateStatusBanner("Clipboard shortlink: " + m[0]);
            }
          }).catch(function () {});
        }
      }, 350);
    }
  }, true);

  function findOfferCardContainer(btn) {
    var node = btn;
    var bestFallback = null;
    for (var depth = 0; depth < 12 && node && node.parentElement; depth++) {
      node = node.parentElement;
      if (node.tagName === "BODY" || node.tagName === "MAIN") break;
      var getLinkBtns = Array.prototype.filter.call(
        node.querySelectorAll("button"),
        function (b) { return (b.innerText || "").trim() === "Lấy link"; }
      );
      if (getLinkBtns.length > 1) {
        // Climbed past the single card into the multi-card grid wrapper
        break;
      }
      if (getLinkBtns.length !== 1) continue;

      var txt = (node.innerText || "");
      var hasCommission = txt.indexOf("Tỉ lệ hoa hồng") !== -1 || txt.indexOf("hoa hồng") !== -1;
      var hasPrice = txt.indexOf("₫") !== -1;
      if (!hasCommission && !hasPrice) continue;

      bestFallback = node;
      // Keep climbing until we find a REAL product photo (not just the tiny XTRA/Mall SVG badge!)
      var imgs = node.querySelectorAll("img");
      var hasRealImg = false;
      for (var i = 0; i < imgs.length; i++) {
        var cand = imgs[i].currentSrc || imgs[i].src || imgs[i].getAttribute("data-src") || "";
        if (isRealProductImageUrl(cand, imgs[i])) {
          hasRealImg = true;
          break;
        }
      }
      if (!hasRealImg) {
        var bgNodes = node.querySelectorAll("[style*='background-image']");
        for (var b = 0; b < bgNodes.length; b++) {
          var st = bgNodes[b].style && bgNodes[b].style.backgroundImage ? bgNodes[b].style.backgroundImage : "";
          var mBg = st.match(/url\(["']?(https?:\/\/[^"')]+)["']?\)/i);
          if (mBg && isRealProductImageUrl(mBg[1], null)) {
            hasRealImg = true;
            break;
          }
        }
      }
      if (hasRealImg) {
        return node;
      }
    }
    return bestFallback;
  }

  function isCardCheckboxChecked(card) {
    var cb = card.querySelector('input[type="checkbox"]');
    if (cb && cb.checked) return true;
    if (card.querySelector('.ant-checkbox-checked, .shopee-checkbox--checked, [aria-checked="true"], [class*="checkbox"][class*="checked"]')) return true;
    return false;
  }

  function isRealProductImageUrl(url, imgEl) {
    if (!url || typeof url !== "string") return false;
    var u = url.trim();
    if (!/^https?:\/\//i.test(u)) return false;
    if (/\.svg(\?|$)/i.test(u)) return false;
    if (/\/static\/img\/|label_|badge|icon|logo|avatar|voucher|sprite/i.test(u)) return false;
    if (!/susercontent\.com|shopee/i.test(u)) return false;
    if (imgEl && imgEl.complete && imgEl.naturalWidth > 0 && (imgEl.naturalWidth < 120 || imgEl.naturalHeight < 120)) {
      return false;
    }
    return true;
  }

  function normalizeTitleKey(text) {
    return String(text || "")
      .toLowerCase()
      .replace(/[^a-z0-9\u00c0-\u1ef9]+/g, " ")
      .trim()
      .slice(0, 48);
  }

  function findMatchedOffer(title, imageUrls, ids) {
    if (ids && ids.itemId && state.offerMap[ids.itemId]) {
      return state.offerMap[ids.itemId];
    }
    var targetKey = normalizeTitleKey(title);
    var keys = Object.keys(state.offerMap);
    for (var i = 0; i < keys.length; i++) {
      var cand = state.offerMap[keys[i]];
      if (!cand) continue;
      if (imageUrls && imageUrls.length && Array.isArray(cand.image_urls)) {
        for (var j = 0; j < imageUrls.length; j++) {
          if (cand.image_urls.indexOf(imageUrls[j]) !== -1) return cand;
        }
      }
      var candKey = normalizeTitleKey(cand.title);
      if (targetKey.length >= 10 && candKey.length >= 10) {
        if (candKey.indexOf(targetKey.slice(0, 24)) === 0 || targetKey.indexOf(candKey.slice(0, 24)) === 0) {
          return cand;
        }
      }
    }
    return {};
  }

  function extractOfferCardData(card) {
    var linkEl = card.querySelector("a[href]");
    var href = linkEl ? linkEl.href : "";
    var ids = extractIdsFromUrl(href);

    var imgEls = card.querySelectorAll("img");
    var imageUrls = [];
    for (var i = 0; i < imgEls.length; i++) {
      var el = imgEls[i];
      var candidates = [el.currentSrc, el.src, el.getAttribute("data-src")];
      var srcset = el.getAttribute("srcset") || "";
      if (srcset) {
        var firstSrc = srcset.split(",")[0].trim().split(" ")[0];
        if (firstSrc) candidates.push(firstSrc);
      }
      for (var c = 0; c < candidates.length; c++) {
        var src = candidates[c] || "";
        if (isRealProductImageUrl(src, el) && imageUrls.indexOf(src) === -1) {
          imageUrls.push(src);
        }
      }
    }
    // Also inspect CSS background-image thumbnails (common on Shopee React cards)
    var bgNodes = card.querySelectorAll("[style*='background-image']");
    for (var b = 0; b < bgNodes.length; b++) {
      var st = bgNodes[b].style && bgNodes[b].style.backgroundImage ? bgNodes[b].style.backgroundImage : "";
      var mBg = st.match(/url\(["']?(https?:\/\/[^"')]+)["']?\)/i);
      if (mBg && isRealProductImageUrl(mBg[1], null) && imageUrls.indexOf(mBg[1]) === -1) {
        imageUrls.push(mBg[1]);
      }
    }

    var textLines = (card.innerText || "").split(/\r?\n/).map(function (s) { return s.trim(); }).filter(Boolean);
    var title = "";
    if (linkEl && (linkEl.getAttribute("title") || linkEl.innerText || "").trim().length > 6) {
      title = (linkEl.getAttribute("title") || linkEl.innerText).trim();
    }
    if (!title) {
      for (var t = 0; t < textLines.length; t++) {
        var line = textLines[t];
        if (
          line.length > 8 &&
          line.indexOf("₫") === -1 &&
          line.indexOf("Tỉ lệ hoa hồng") === -1 &&
          line.indexOf("lượt bán") === -1 &&
          line !== "Lấy link" &&
          line.indexOf("Làm Ngay") === -1 &&
          line.indexOf("Gửi Hub") === -1 &&
          line.indexOf("HOA HỒNG") === -1
        ) {
          title = line;
          break;
        }
      }
    }

    var fullText = card.innerText || "";
    var priceMatch = fullText.match(/₫\s*[\d.,]+/);
    var commMatch = fullText.match(/Tỉ lệ hoa hồng\s*(\d+(?:[.,]\d+)?%)/i) || fullText.match(/(\d+(?:[.,]\d+)?%)/);
    var salesMatch = fullText.match(/([\d.,]+\s*[kmtr]*\+?)\s*lượt\s*bán/i);

    var apiCached = findMatchedOffer(title, imageUrls, ids);
    var externalId = ids.itemId || apiCached.external_id || hashTitleFallback(title);
    var shopId = ids.shopId || apiCached.shop_id || "";
    var suggestion = window.AffiliateNicheMatcher
      ? window.AffiliateNicheMatcher.suggestNicheAndTemplate(title || apiCached.title)
      : { niche_id: "kitchen_gadgets", template_id: "tpl_ugc_handheld_review" };

    var shortLink = state.shortlinksByItem[externalId] || apiCached.short_link || "";
    var realProductUrl = (href && href.indexOf("shopee.vn") !== -1)
      ? href
      : (apiCached.product_url || (/^\d+$/.test(externalId) && shopId ? ("https://shopee.vn/product/" + shopId + "/" + externalId) : ""));

    var item = mergeProductItem(apiCached, {
      external_id: externalId,
      shop_id: shopId,
      title: title || apiCached.title || "Sản phẩm Shopee",
      niche_id: suggestion.niche_id,
      template_id: suggestion.template_id,
      price: parseVndPrice(priceMatch ? priceMatch[0] : apiCached.price),
      commission_rate: parseCommissionRate(commMatch ? commMatch[1] : apiCached.commission_rate),
      sales_volume: parseSalesVolume(salesMatch ? salesMatch[0] : apiCached.sales_volume),
      stock_status: "in_stock",
      rating: apiCached.rating || 4.8,
      product_url: realProductUrl,
      affiliate_base_url: shortLink || apiCached.affiliate_base_url || realProductUrl || location.href,
      short_link: shortLink,
      image_urls: imageUrls,
      video_urls: [],
      is_extra_commission: /XTRA/i.test(fullText),
      is_mall: /\bMall\b/i.test(fullText)
    });

    if (state.pdpByItem[externalId]) {
      item = mergeProductItem(item, state.pdpByItem[externalId]);
    }
    if (state.reviewByItem[externalId]) {
      item = mergeProductItem(item, state.reviewByItem[externalId]);
    }
    return item;
  }

  function autoAcquireShortlinkForCard(card, item) {
    if (item && item.short_link && item.short_link.indexOf("s.shopee.vn") !== -1) {
      return Promise.resolve(item);
    }
    var nativeGetLinkBtn = Array.prototype.find.call(
      card ? card.querySelectorAll("button") : [],
      function (b) { return (b.innerText || "").trim() === "Lấy link"; }
    );
    if (!nativeGetLinkBtn) {
      return Promise.resolve(item);
    }
    return new Promise(function (resolve) {
      var beforeLink = state.lastShortlink ? state.lastShortlink.short_link : "";
      var finished = false;
      function done(foundLink) {
        if (finished) return;
        finished = true;
        // Close Shopee's Get Link modal smoothly if it opened
        var closeBtn = document.querySelector(".ant-modal-close, [aria-label='Close'], .shopee-modal__close");
        if (closeBtn) {
          try { closeBtn.click(); } catch (_) {}
        }
        if (foundLink) {
          item.short_link = foundLink;
          item.affiliate_base_url = foundLink;
          if (item.external_id) state.shortlinksByItem[item.external_id] = foundLink;
        }
        resolve(item);
      }

      try {
        nativeGetLinkBtn.click();
      } catch (_) {
        done("");
        return;
      }

      var tries = 0;
      var poll = setInterval(function () {
        tries += 1;
        // 1. Check API hook captured shortlink
        if (item.external_id && state.shortlinksByItem[item.external_id]) {
          clearInterval(poll);
          done(state.shortlinksByItem[item.external_id]);
          return;
        }
        if (state.lastShortlink && state.lastShortlink.short_link && state.lastShortlink.short_link !== beforeLink) {
          clearInterval(poll);
          done(state.lastShortlink.short_link);
          return;
        }
        // 2. Check visible Shopee modal text/input for s.shopee.vn
        var modal = document.querySelector(".ant-modal-content, [role='dialog']");
        if (modal) {
          var mText = (modal.innerText || "") + " " + Array.prototype.map.call(modal.querySelectorAll("input, textarea"), function (el) { return el.value || ""; }).join(" ");
          var mLink = mText.match(/https?:\/\/s\.shopee\.vn\/[A-Za-z0-9_-]+/i);
          if (mLink) {
            clearInterval(poll);
            done(mLink[0]);
            return;
          }
        }
        if (tries >= 12) {
          clearInterval(poll);
          done("");
        }
      }, 200);
    });
  }

  function collectActiveSelection() {
    var merged = {};
    // 1. Collect items checked natively via Shopee's own card checkboxes
    document.querySelectorAll("[data-ac-item-id]").forEach(function (card) {
      if (isCardCheckboxChecked(card)) {
        var it = extractOfferCardData(card);
        merged[it.external_id] = it;
      }
    });
    // 2. Also include items added explicitly via + Giỏ / internal selection
    Object.keys(state.selectedIds).forEach(function (k) {
      merged[k] = state.selectedIds[k];
    });
    return Object.keys(merged).map(function (k) { return merged[k]; });
  }

  function applyCardFilter(card, item) {
    var f = state.filter;
    var commPct = item.commission_rate != null ? item.commission_rate * 100 : 0;
    var sales = item.sales_volume != null ? item.sales_volume : 0;
    var pass = commPct >= f.minCommPct && sales >= f.minSales && (!f.onlyXtraOrMall || item.is_extra_commission || item.is_mall);
    if (pass) {
      card.classList.remove("ac-card-dimmed");
    } else {
      card.classList.add("ac-card-dimmed");
    }
  }

  function sendItemsOneClick(items, triggerBtn) {
    if (!items || !items.length) {
      updateStatusBanner("Hãy tích vào checkbox trên sản phẩm (hoặc bấm Làm Ngay) trước.");
      return;
    }
    if (triggerBtn && triggerBtn.dataset.acSending === "1") return;
    if (triggerBtn) {
      triggerBtn.dataset.acSending = "1";
      triggerBtn.disabled = true;
      triggerBtn.textContent = "⏳ Đang xử lý...";
    }
    var tgCheck = document.getElementById("ac-push-telegram");
    var alsoPushTelegram = tgCheck ? !!tgCheck.checked : true;
    updateStatusBanner("Đang lấy shortlink, ảnh/video & đẩy " + items.length + " SP sang Hub...");
    chrome.runtime.sendMessage({
      type: "EXT_INGEST_ITEMS",
      mode: "create_job",
      deepEnrich: true,
      also_push_telegram: alsoPushTelegram,
      items: items
    }, function (resp) {
      if (triggerBtn) {
        triggerBtn.dataset.acSending = "0";
        triggerBtn.disabled = false;
      }
      if (chrome.runtime.lastError || !resp || !resp.ok) {
        if (triggerBtn) triggerBtn.textContent = "⚠️ Thử lại";
        var errMsg = (resp && resp.error) || (chrome.runtime.lastError && chrome.runtime.lastError.message) || "Không kết nối được Hub http://127.0.0.1:8000 (hãy chạy start_affiliate_hub.bat).";
        if (String(errMsg).indexOf("Chưa cấu hình Local Token") !== -1) {
          errMsg = "Service Worker extension đang lưu cache bản cũ! Mở chrome://extensions bấm ↻ Reload lại 'Shopee Affiliate Clipper' rồi bấm F5 trang này.";
        }
        updateStatusBanner("❌ " + errMsg);
        return;
      }
      var base = (resp.hub_url || "http://127.0.0.1:8000").replace(/\/+$/, "");
      if (triggerBtn) {
        triggerBtn.classList.add("ac-btn-sent");
        triggerBtn.textContent = "✓ Đã vào SX";
      }
      if (resp.created_jobs && resp.created_jobs.length) {
        var first = resp.created_jobs[0];
        var tgNote = resp.telegram_pushed_count ? (" · ✈️ " + resp.telegram_pushed_count + " Deal Tele") : "";
        var dupNote = first.reused_existing ? " (dùng lại Job đang chạy)" : "";
        updateStatusBanner(
          '✔ Xong! ' + resp.created_jobs.length + ' Job' + dupNote + ' (' + first.local_images_count + ' ảnh, ' + first.local_videos_count + ' video' + tgNote + '). ' +
          '<a href="' + base + '/autonomous#factory" target="_blank" style="color:#38bdf8;font-weight:700;">Xem Xưởng Live ↗</a>',
          true
        );
      } else {
        updateStatusBanner('✔ Đã đẩy ' + (resp.saved_count || items.length) + ' SP! <a href="' + base + '/autonomous" target="_blank" style="color:#38bdf8;font-weight:700;">Mở Hub ↗</a>', true);
      }
    });
  }

  function injectButtonsOnOfferCards() {
    if (location.hostname !== "affiliate.shopee.vn") return;

    var buttons = document.querySelectorAll("button");
    buttons.forEach(function (btn) {
      if ((btn.innerText || "").trim() !== "Lấy link") return;
      if (btn.dataset.acInjected === "1") return;
      var card = findOfferCardContainer(btn);
      if (!card) return;
      btn.dataset.acInjected = "1";

      var wrap = document.createElement("span");
      wrap.className = "ac-card-actions";

      var sendBtn = document.createElement("button");
      sendBtn.type = "button";
      sendBtn.className = "ac-btn";
      sendBtn.textContent = "⚡ Làm Ngay";

      var item = extractOfferCardData(card);
      card.dataset.acItemId = item.external_id;
      applyCardFilter(card, item);

      sendBtn.addEventListener("click", function (ev) {
        ev.preventDefault();
        ev.stopPropagation();
        if (sendBtn.dataset.acSending === "1") return;
        sendBtn.textContent = "🔗 Lấy link...";
        var latest = extractOfferCardData(card);
        autoAcquireShortlinkForCard(card, latest).then(function (readyItem) {
          sendItemsOneClick([readyItem], sendBtn);
        });
      });

      wrap.appendChild(sendBtn);
      btn.insertAdjacentElement("afterend", wrap);
    });
    updateFloatingCount();
  }

  function extractCurrentShopeePdp() {
    var ids = extractIdsFromUrl(location.href);
    var itemId = ids.itemId;
    var cachedPdp = (itemId && state.pdpByItem[itemId]) || {};
    var cachedRev = (itemId && state.reviewByItem[itemId]) || state.reviewByItem.current || {};

    var titleEl = document.querySelector("h1") || document.querySelector("[data-sqe='name']");
    var title = cachedPdp.title || (titleEl ? titleEl.innerText.trim() : document.title.replace(/\s*\|\s*Shopee.*$/i, "").trim());

    var imgEls = document.querySelectorAll("img[src*='susercontent.com'], img[src*='shopee']");
    var imgs = Array.isArray(cachedPdp.image_urls) ? cachedPdp.image_urls.filter(function (u) { return isRealProductImageUrl(u, null); }) : [];
    for (var i = 0; i < imgEls.length; i++) {
      var s = imgEls[i].currentSrc || imgEls[i].src || "";
      if (isRealProductImageUrl(s, imgEls[i]) && imgs.indexOf(s) === -1) {
        imgs.push(s);
      }
    }
    if (Array.isArray(cachedRev.image_urls)) {
      cachedRev.image_urls.forEach(function (u) {
        if (isRealProductImageUrl(u, null) && imgs.indexOf(u) === -1) imgs.push(u);
      });
    }

    var vids = Array.isArray(cachedPdp.video_urls) ? cachedPdp.video_urls.slice() : [];
    var vidEls = document.querySelectorAll("video source, video[src]");
    for (var v = 0; v < vidEls.length; v++) {
      var vs = vidEls[v].src || "";
      if (vs && vs.indexOf("http") === 0 && vids.indexOf(vs) === -1) vids.push(vs);
    }
    if (Array.isArray(cachedRev.video_urls)) {
      cachedRev.video_urls.forEach(function (u) {
        if (u && vids.indexOf(u) === -1) vids.push(u);
      });
    }

    // Extract DOM technical specs ("Chi tiết sản phẩm") + description bullets if PDP API cache is partial
    var facts = Array.isArray(cachedPdp.product_facts) ? cachedPdp.product_facts.slice() : [];
    if (facts.length < 4) {
      var specLabels = document.querySelectorAll("div label");
      for (var sl = 0; sl < specLabels.length && facts.length < 10; sl++) {
        var kTxt = (specLabels[sl].innerText || "").trim();
        var par = specLabels[sl].parentElement;
        if (!kTxt || kTxt.length > 40 || !par) continue;
        var vTxt = (par.innerText || "").replace(kTxt, "").trim();
        if (vTxt && vTxt.length <= 120 && vTxt.indexOf("\n") === -1) {
          var pair = kTxt + ": " + vTxt;
          if (facts.indexOf(pair) === -1) facts.push(pair);
        }
      }
    }

    var bodyTxt = document.body ? document.body.innerText : "";
    var priceM = bodyTxt.match(/₫\s*([\d.]+)/);
    var soldM = bodyTxt.match(/([\d.,]+\s*[kmtr]*\+?)\s*Đã\s*bán/i);

    var suggestion = window.AffiliateNicheMatcher
      ? window.AffiliateNicheMatcher.suggestNicheAndTemplate(title)
      : { niche_id: "kitchen_gadgets", template_id: "tpl_ugc_handheld_review" };

    var extId = itemId || hashTitleFallback(title);
    var shortLink = state.shortlinksByItem[extId] || (state.lastShortlink && state.lastShortlink.short_link) || "";

    return {
      external_id: extId,
      shop_id: ids.shopId || cachedPdp.shop_id || "",
      title: title || "Sản phẩm Shopee",
      niche_id: suggestion.niche_id,
      template_id: suggestion.template_id,
      price: cachedPdp.price != null ? cachedPdp.price : parseVndPrice(priceM ? priceM[0] : null),
      commission_rate: null,
      sales_volume: cachedPdp.sales_volume != null ? cachedPdp.sales_volume : parseSalesVolume(soldM ? soldM[0] : null),
      rating: cachedPdp.rating || 4.8,
      stock_status: cachedPdp.stock_status || "in_stock",
      product_url: location.href.split("?")[0],
      affiliate_base_url: shortLink || location.href.split("?")[0],
      short_link: shortLink,
      image_urls: imgs.slice(0, 10),
      video_urls: vids.slice(0, 4),
      product_facts: facts.slice(0, 12)
    };
  }

  function refreshShopeePdpBadge() {
    if (!state.isShopeePdp) return;
    var badge = document.getElementById("ac-pdp-counts");
    if (!badge) return;
    var cur = extractCurrentShopeePdp();
    badge.textContent = cur.image_urls.length + " ảnh · " + cur.video_urls.length + " video";
  }

  function mountFloatingBar() {
    if (document.getElementById("ac-floating-bar")) return;
    var bar = document.createElement("div");
    bar.id = "ac-floating-bar";

    if (state.isShopeePdp) {
      bar.innerHTML = [
        '<div class="ac-bar-header">',
        '  <span>⚡ Sản Xuất Video Affiliate</span>',
        '  <span id="ac-pdp-counts" style="color:#34d399;font-size:11px;">0 ảnh · 0 video</span>',
        '</div>',
        '<div class="ac-filter-row">',
        '  <button id="ac-pdp-send-btn" type="button" class="ac-btn" style="width:100%;justify-content:center;padding:8px;background:#059669;border-color:#10b981;">🚀 Sản Xuất Video Ngay</button>',
        '</div>',
        '<div id="ac-status-line" class="ac-bar-status">1 bấm: tự lấy gallery ảnh, video shop/review &amp; tạo Job.</div>'
      ].join("");
      document.body.appendChild(bar);
      refreshShopeePdpBadge();

      document.getElementById("ac-pdp-send-btn").addEventListener("click", function () {
        var cur = extractCurrentShopeePdp();
        sendItemsOneClick([cur], this);
      });
      return;
    }

    // affiliate.shopee.vn: clean 1-click bar synced with Shopee's native checkboxes!
    bar.innerHTML = [
      '<div class="ac-bar-header">',
      '  <span>⚡ Sản Xuất Video Từ Shopee</span>',
      '  <span id="ac-selected-count" style="color:#34d399;font-size:11px;">0 đã tích</span>',
      '</div>',
      '<div class="ac-filter-row">',
      '  <label>HH≥<input id="ac-min-comm" type="number" min="0" max="100" value="0">%</label>',
      '  <label>Bán≥<input id="ac-min-sales" type="number" min="0" value="0"></label>',
      '  <label><input id="ac-only-xtra" type="checkbox"> Xtra/Mall</label>',
      '</div>',
      '<div class="ac-filter-row">',
      '  <label style="font-size:11px;color:#38bdf8;"><input id="ac-push-telegram" type="checkbox" checked> ✈️ Bắn Deal Telegram song song</label>',
      '</div>',
      '<div class="ac-filter-row">',
      '  <button id="ac-send-batch" type="button" class="ac-btn" style="width:100%;justify-content:center;padding:8px;font-size:12px;background:#059669;border-color:#10b981;">🚀 Sản Xuất Ngay (0 SP đã tích)</button>',
      '</div>',
      '<div id="ac-status-line" class="ac-bar-status">Tích checkbox trên SP rồi bấm nút xanh để tự đẩy sản xuất luôn.</div>'
    ].join("");
    document.body.appendChild(bar);

    function rerunFilter() {
      state.filter.minCommPct = Number(document.getElementById("ac-min-comm").value || 0);
      state.filter.minSales = Number(document.getElementById("ac-min-sales").value || 0);
      state.filter.onlyXtraOrMall = !!document.getElementById("ac-only-xtra").checked;
      document.querySelectorAll("[data-ac-item-id]").forEach(function (card) {
        applyCardFilter(card, extractOfferCardData(card));
      });
    }

    document.getElementById("ac-min-comm").addEventListener("input", rerunFilter);
    document.getElementById("ac-min-sales").addEventListener("input", rerunFilter);
    document.getElementById("ac-only-xtra").addEventListener("change", rerunFilter);

    document.getElementById("ac-send-batch").addEventListener("click", function () {
      var selected = collectActiveSelection();
      syncBasketToStorage(selected);
      sendItemsOneClick(selected, this);
    });

    // Listen to ANY native checkbox toggle on Shopee Affiliate cards / Select All
    document.addEventListener("change", function (ev) {
      if (ev.target && ev.target.type === "checkbox" && !ev.target.closest("#ac-floating-bar")) {
        setTimeout(updateFloatingCount, 50);
      }
    }, true);
    document.addEventListener("click", function (ev) {
      if (ev.target && !ev.target.closest("#ac-floating-bar")) {
        setTimeout(updateFloatingCount, 100);
      }
    }, true);
  }

  function updateFloatingCount() {
    if (state.isShopeePdp) return;
    var selected = collectActiveSelection();
    var countEl = document.getElementById("ac-selected-count");
    var btnEl = document.getElementById("ac-send-batch");
    if (countEl) countEl.textContent = selected.length + " đã tích";
    if (btnEl && !btnEl.classList.contains("ac-btn-sent")) {
      btnEl.textContent = "🚀 Sản Xuất Ngay (" + selected.length + " SP đã tích)";
    }
    syncBasketToStorage(selected);
  }

  function syncBasketToStorage(list) {
    var payload = list || collectActiveSelection();
    chrome.storage.local.set({ ac_basket: payload }).catch(function () {});
  }

  chrome.runtime.onMessage.addListener(function (msg, _sender, sendResponse) {
    if (!msg || !msg.type) return;
    if (msg.type === "CLIPPER_SCAN_PAGE") {
      if (state.isShopeePdp) {
        sendResponse({ ok: true, pageType: "pdp", items: [extractCurrentShopeePdp()] });
        return true;
      }
      injectButtonsOnOfferCards();
      var checked = collectActiveSelection();
      var scanned = checked.length ? checked : [];
      if (!scanned.length) {
        document.querySelectorAll("[data-ac-item-id]").forEach(function (card) {
          if (!card.classList.contains("ac-card-dimmed")) {
            scanned.push(extractOfferCardData(card));
          }
        });
      }
      sendResponse({ ok: true, pageType: "offer_grid", items: scanned });
      return true;
    }

    if (msg.type === "CLIPPER_FETCH_PDP_IN_TAB" && msg.shopId && msg.itemId) {
      Promise.all([
        fetch("/api/v4/pdp/get_pc?shop_id=" + encodeURIComponent(msg.shopId) + "&item_id=" + encodeURIComponent(msg.itemId), { credentials: "include" })
          .then(function (r) { return r.ok ? r.json() : null; }).catch(function () { return null; }),
        fetch("/api/v4/item/get_ratings?itemid=" + encodeURIComponent(msg.itemId) + "&shopid=" + encodeURIComponent(msg.shopId) + "&limit=6&offset=0&type=0", { credentials: "include" })
          .then(function (r) { return r.ok ? r.json() : null; }).catch(function () { return null; })
      ]).then(function (results) {
        sendResponse({ ok: true, pdp: results[0], ratings: results[1] });
      });
      return true;
    }
  });

  function init() {
    mountFloatingBar();
    injectButtonsOnOfferCards();
    var debounceTimer = null;
    var observer = new MutationObserver(function () {
      if (debounceTimer) clearTimeout(debounceTimer);
      debounceTimer = setTimeout(injectButtonsOnOfferCards, 350);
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
