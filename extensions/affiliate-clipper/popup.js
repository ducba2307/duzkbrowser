"use strict";

var popupState = {
  items: [],
  config: null,
  settings: null
};

function showStatus(html, isErr) {
  var box = document.getElementById("status-box");
  box.style.display = "block";
  box.style.borderColor = isErr ? "#be123c" : "#059669";
  box.style.color = isErr ? "#fda4af" : "#a7f3d0";
  box.innerHTML = html;
}

function escapeHtml(text) {
  return String(text || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function populateDropdowns(config) {
  var nicheSel = document.getElementById("niche-select");
  var tplSel = document.getElementById("template-select");
  var niches = (config && config.niches) || [
    { id: "kitchen_gadgets", name: "Đồ gia dụng & Nhà bếp" },
    { id: "health_wellness", name: "Sức khoẻ & Thảo mộc" },
    { id: "beauty_skincare", name: "Làm đẹp & Skincare" },
    { id: "fashion_accessories", name: "Thời trang & Phụ kiện" },
    { id: "car_gadgets", name: "Xe hơi" },
    { id: "food_snacks", name: "Đồ ăn vặt" },
    { id: "tech_electronics", name: "Công nghệ & Điện tử" },
    { id: "mom_and_baby", name: "Mẹ & Bé" },
    { id: "drama_family_tips", name: "Mẹo vặt & Gia đình" },
    { id: "nostalgia_8x9x", name: "Hoài niệm / Sách / Phong thủy" }
  ];
  var templates = (config && config.templates) || [
    { id: "tpl_ugc_handheld_review", name: "UGC Review Cầm Tay (Hybrid)" },
    { id: "tpl_dn_koc_podcast_sales", name: "DeepNiche — KOC Podcast Bán Hàng" },
    { id: "tpl_zero_ai_fast_slideshow", name: "Siêu Tiết Kiệm 0-Credit" }
  ];

  nicheSel.innerHTML = "";
  niches.forEach(function (n) {
    var opt = document.createElement("option");
    opt.value = n.id;
    opt.textContent = n.name;
    nicheSel.appendChild(opt);
  });

  tplSel.innerHTML = '<option value="">-- Tự chọn theo Ngách --</option>';
  templates.forEach(function (t) {
    var opt = document.createElement("option");
    opt.value = t.id;
    opt.textContent = t.name;
    tplSel.appendChild(opt);
  });

  if (popupState.items.length && window.AffiliateNicheMatcher) {
    var guess = window.AffiliateNicheMatcher.suggestNicheAndTemplate(popupState.items[0].title);
    nicheSel.value = guess.niche_id;
    tplSel.value = guess.template_id;
  }
}

function renderBasket() {
  var listEl = document.getElementById("items-list");
  document.getElementById("item-count").textContent = String(popupState.items.length);
  if (!popupState.items.length) {
    listEl.innerHTML = '<div style="color:#64748b;text-align:center;padding:18px 8px;">Mở trang <b>affiliate.shopee.vn</b> hoặc <b>shopee.vn</b> rồi bấm "Quét SP" hoặc "+ Giỏ".</div>';
    return;
  }

  listEl.innerHTML = "";
  popupState.items.forEach(function (item, idx) {
    var row = document.createElement("div");
    row.className = "prod-row";
    var img = (item.image_urls && item.image_urls[0]) || "";
    var priceTxt = item.price != null ? Number(item.price).toLocaleString("vi-VN") + "đ" : "N/A";
    var commTxt = item.commission_rate != null ? ((item.commission_rate * 100).toFixed(1) + "%") : "?%";
    var vidCnt = (item.video_urls && item.video_urls.length) || 0;
    var imgCnt = (item.image_urls && item.image_urls.length) || 0;

    row.innerHTML = [
      '<img src="' + escapeHtml(img) + '" alt="" />',
      '<div class="prod-meta">',
      '  <div class="prod-title" title="' + escapeHtml(item.title) + '">' + escapeHtml(item.title) + '</div>',
      '  <div class="prod-sub">' + escapeHtml(priceTxt) + ' · HH ' + escapeHtml(commTxt) + ' · ' + imgCnt + ' ảnh · ' + vidCnt + ' video</div>',
      '  <input class="shortlink-input" data-idx="' + idx + '" type="text" placeholder="Shortlink s.shopee.vn/... (tự bắt hoặc dán tay)" value="' + escapeHtml(item.short_link || "") + '" />',
      '</div>',
      '<button class="btn btn-ghost" data-del="' + idx + '" style="flex:0 0 auto;padding:3px 6px;">✕</button>'
    ].join("");
    listEl.appendChild(row);
  });

  listEl.querySelectorAll(".shortlink-input").forEach(function (inp) {
    inp.addEventListener("input", function () {
      var idx = Number(inp.dataset.idx);
      var v = inp.value.trim();
      popupState.items[idx].short_link = v;
      if (v) popupState.items[idx].affiliate_base_url = v;
      chrome.storage.local.set({ ac_basket: popupState.items });
    });
  });

  listEl.querySelectorAll("[data-del]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var idx = Number(btn.dataset.del);
      popupState.items.splice(idx, 1);
      chrome.storage.local.set({ ac_basket: popupState.items });
      renderBasket();
    });
  });

  if (popupState.items[0] && window.AffiliateNicheMatcher) {
    var guess = window.AffiliateNicheMatcher.suggestNicheAndTemplate(popupState.items[0].title);
    var nicheSel = document.getElementById("niche-select");
    var tplSel = document.getElementById("template-select");
    if (nicheSel.querySelector('option[value="' + guess.niche_id + '"]')) nicheSel.value = guess.niche_id;
    if (tplSel.querySelector('option[value="' + guess.template_id + '"]')) tplSel.value = guess.template_id;
  }
}

function loadConfigFromHub() {
  var pill = document.getElementById("conn-pill");
  chrome.runtime.sendMessage({ type: "EXT_GET_CONFIG" }, function (resp) {
    if (chrome.runtime.lastError || !resp || !resp.ok) {
      pill.className = "pill err";
      pill.textContent = "Hub chưa mở (8000)";
      if (resp && resp.settings) {
        popupState.settings = resp.settings;
        document.getElementById("hub-url").value = resp.settings.hubUrl || "http://127.0.0.1:8000";
        document.getElementById("ext-token").value = resp.settings.extensionToken || "";
        document.getElementById("sub-id").value = resp.settings.subId || "";
        document.getElementById("mode-select").value = resp.settings.defaultMode || "create_job";
      }
      populateDropdowns(null);
      showStatus("Đang chờ kết nối tự động tới Hub http://127.0.0.1:8000...", true);
      return;
    }

    popupState.config = resp.config;
    popupState.settings = resp.settings;
    document.getElementById("hub-url").value = resp.settings.hubUrl;
    document.getElementById("ext-token").value = resp.settings.extensionToken;
    document.getElementById("sub-id").value = resp.settings.subId || "";
    document.getElementById("mode-select").value = resp.settings.defaultMode || "create_job";

    pill.className = "pill ok";
    pill.textContent = "Hub Online · " + (resp.config.templates ? resp.config.templates.length : 0) + " mẫu";
    populateDropdowns(resp.config);
  });
}

document.addEventListener("DOMContentLoaded", function () {
  chrome.storage.local.get(["ac_basket", "ac_last_shortlink"], function (data) {
    if (Array.isArray(data && data.ac_basket)) {
      popupState.items = data.ac_basket;
      renderBasket();
    }
    if (data && data.ac_last_shortlink && data.ac_last_shortlink.short_link) {
      document.getElementById("last-shortlink-badge").textContent = "Mới bắt: " + data.ac_last_shortlink.short_link.replace("https://", "");
    }
  });

  loadConfigFromHub();

  document.getElementById("toggle-settings").addEventListener("click", function () {
    var p = document.getElementById("settings-panel");
    p.style.display = p.style.display === "none" ? "block" : "none";
  });

  document.getElementById("save-settings").addEventListener("click", function () {
    var next = {
      hubUrl: document.getElementById("hub-url").value.trim() || "http://127.0.0.1:8000",
      extensionToken: document.getElementById("ext-token").value.trim(),
      subId: document.getElementById("sub-id").value.trim(),
      defaultMode: document.getElementById("mode-select").value
    };
    chrome.runtime.sendMessage({ type: "EXT_SAVE_SETTINGS", settings: next }, function () {
      showStatus("Đã lưu cấu hình. Đang kiểm tra kết nối Hub...", false);
      loadConfigFromHub();
    });
  });

  document.getElementById("scan-page-btn").addEventListener("click", function () {
    chrome.tabs.query({ active: true, currentWindow: true }, function (tabs) {
      var tab = tabs && tabs[0];
      if (!tab) return;
      chrome.tabs.sendMessage(tab.id, { type: "CLIPPER_SCAN_PAGE" }, function (resp) {
        if (chrome.runtime.lastError || !resp || !resp.ok) {
          showStatus("Hãy mở trang Shopee Affiliate hoặc trang sản phẩm shopee.vn trước.", true);
          return;
        }
        popupState.items = resp.items || [];
        chrome.storage.local.set({ ac_basket: popupState.items });
        renderBasket();
        showStatus("Đã quét được " + popupState.items.length + " sản phẩm từ trang hiện tại.", false);
      });
    });
  });

  document.getElementById("clear-basket-btn").addEventListener("click", function () {
    popupState.items = [];
    chrome.storage.local.set({ ac_basket: [] });
    renderBasket();
  });

  document.getElementById("send-hub-btn").addEventListener("click", function () {
    if (!popupState.items.length) {
      showStatus("Giỏ đang trống. Hãy bấm 'Quét SP' trước.", true);
      return;
    }
    var mode = document.getElementById("mode-select").value;
    var nicheId = document.getElementById("niche-select").value;
    var templateId = document.getElementById("template-select").value || null;
    var deepEnrich = !!document.getElementById("deep-enrich").checked;

    showStatus("Đang đẩy " + popupState.items.length + " SP & tải media về Hub...", false);
    chrome.runtime.sendMessage({
      type: "EXT_INGEST_ITEMS",
      mode: mode,
      niche_id: nicheId,
      template_id: templateId,
      deepEnrich: deepEnrich,
      items: popupState.items
    }, function (resp) {
      if (chrome.runtime.lastError || !resp || !resp.ok) {
        showStatus((resp && resp.error) || "Gửi thất bại. Kiểm tra Token và Hub đang chạy.", true);
        return;
      }
      var hubBase = ((popupState.settings && popupState.settings.hubUrl) || "http://127.0.0.1:8000").replace(/\/+$/, "");
      if (resp.created_jobs && resp.created_jobs.length) {
        var firstJob = resp.created_jobs[0];
        showStatus(
          "✔ Đã lưu " + resp.saved_count + " SP & tạo " + resp.created_jobs.length + " Job (" +
          firstJob.local_images_count + " ảnh, " + firstJob.local_videos_count + " video).<br/>" +
          '<a href="' + escapeHtml(hubBase + firstJob.studio_url) + '" target="_blank">🎬 Mở Studio Video A/B/C</a> · ' +
          '<a href="' + escapeHtml(hubBase + "/autonomous") + '" target="_blank">🤖 Mở Hub</a>',
          false
        );
      } else {
        showStatus(
          "✔ Đã lưu " + resp.saved_count + " SP vào Kho (" + resp.qualified_count + " đạt chuẩn). " +
          '<a href="' + escapeHtml(hubBase + "/autonomous") + '" target="_blank">🤖 Mở Hub ngay</a>',
          false
        );
      }
    });
  });

  document.getElementById("send-deals-tele-btn").addEventListener("click", function () {
    if (!popupState.items.length) {
      showStatus("Giỏ đang trống. Hãy bấm 'Quét SP' trước.", true);
      return;
    }
    var nicheId = document.getElementById("niche-select").value || "general";
    showStatus("Đang đẩy " + popupState.items.length + " deal sang Telegram Deal Hub...", false);
    chrome.runtime.sendMessage({
      type: "EXT_PUSH_DEALS_TELE",
      niche_id: nicheId,
      items: popupState.items
    }, function (resp) {
      if (chrome.runtime.lastError || !resp || !resp.ok) {
        showStatus(escapeHtml((resp && resp.error) || "Đẩy deal thất bại."), true);
        return;
      }
      var hubBase = ((popupState.settings && popupState.settings.hubUrl) || "http://127.0.0.1:8000").replace(/\/+$/, "");
      var created = (resp.results || []).filter(function (r) { return r && r.action === "created"; }).length;
      showStatus(
        "✔ Đã đẩy " + created + "/" + resp.results.length + " deal sang Telegram Hub. " +
        '<a href="' + escapeHtml(hubBase + "/deals") + '" target="_blank">🛍️ Mở Deal Hub</a>',
        false
      );
    });
  });
});
