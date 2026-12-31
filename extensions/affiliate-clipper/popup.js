"use strict";

var UI = window.ClipperUI;

var popupState = {
  items: [],
  hubLinks: [],
  config: null,
  settings: null,
  activeTab: "basket"
};

function byId(id) {
  return document.getElementById(id);
}

function respError(resp, fallback) {
  var last = chrome.runtime.lastError;
  return (resp && resp.error) || (last && last.message) || fallback;
}

function populateDropdowns() {
  var nicheSel = document.getElementById("niche-select");
  var niches = [
    { id: "home_appliances", name: "Gia dụng & Thiết bị nhà" },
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

  nicheSel.textContent = "";
  niches.forEach(function (n) {
    var opt = document.createElement("option");
    opt.value = n.id;
    opt.textContent = n.name;
    nicheSel.appendChild(opt);
  });

  if (popupState.items.length && window.AffiliateNicheMatcher) {
    var guess = window.AffiliateNicheMatcher.suggestNicheAndTemplate(popupState.items[0].title);
    if (nicheSel.querySelector('option[value="' + guess.niche_id + '"]')) {
      nicheSel.value = guess.niche_id;
    }
  }
}

function switchTab(tabName) {
  var hub = tabName === "hub";
  popupState.activeTab = hub ? "hub" : "basket";
  byId("tab-hub-btn").classList.toggle("active", hub);
  byId("tab-basket-btn").classList.toggle("active", !hub);
  byId("tab-hub-btn").setAttribute("aria-selected", hub ? "true" : "false");
  byId("tab-basket-btn").setAttribute("aria-selected", hub ? "false" : "true");
  byId("view-hub").hidden = !hub;
  byId("view-basket").hidden = hub;
  if (hub) loadHubLinks();
}

function saveBasket() {
  chrome.storage.local.set({ ac_basket: popupState.items });
}

// Xoá có hoàn tác, vì giỏ quét lại sẽ mất các link rút gọn đã dán.
function removeWithUndo(nextItems, message) {
  var before = popupState.items;
  popupState.items = nextItems;
  saveBasket();
  renderBasket();
  UI.showStatus(message, "ok", {
    action: {
      label: "Hoàn tác",
      run: function () {
        popupState.items = before;
        saveBasket();
        renderBasket();
      }
    }
  });
}

function renderSendButton() {
  var n = popupState.items.length;
  byId("send-hub-btn").disabled = !n;
  byId("send-hub-label").textContent = n ? "Lưu " + n + " sản phẩm vào DuzkBrowser" : "Lưu vào DuzkBrowser";
}

function renderBasket() {
  var listEl = byId("items-list");
  UI.setCount(byId("item-count"), popupState.items.length);
  byId("clear-basket-btn").hidden = !popupState.items.length;
  renderSendButton();
  listEl.textContent = "";

  if (!popupState.items.length) {
    var paired = !!(popupState.settings && popupState.settings.extensionToken);
    listEl.appendChild(popupState.offline && paired
      ? UI.emptyState("info", "DuzkBrowser chưa mở", "", [
          { label: "Thử lại", run: function () { loadConfigFromHub(); } },
          { label: "Ghép đôi lại", run: function () { UI.toggleSettings(true); } }
        ], [
          "Mở DuzkBrowser trên máy này.",
          "Quay lại đây và bấm Thử lại."
        ])
      : popupState.offline
      ? UI.emptyState("link", "Ghép đôi với DuzkBrowser", "", [
          { label: "Nhập mã PIN", run: function () { UI.toggleSettings(true); byId("pairing-pin").focus(); } }
        ], [
          "Mở DuzkBrowser trên máy này.",
          "Vào mục Local API để lấy mã PIN 6 số.",
          "Bấm nút dưới đây và nhập mã. Chỉ cần làm một lần."
        ])
      : UI.emptyState("package", "Lấy sản phẩm đầu tiên", "", [
          { label: "Mở Shopee Affiliate", href: "https://affiliate.shopee.vn/offer/product_offer" },
          { label: "Mở TikTok Affiliate", href: "https://affiliate.tiktok.com/" }
        ], [
          "Mở trang sản phẩm trên Shopee, Lazada hoặc TikTok Shop.",
          "Mở lại cửa sổ này, bấm Quét trang đang mở.",
          "Bấm Lưu vào DuzkBrowser."
        ]));
    return;
  }

  popupState.items.forEach(function (item, idx) {
    listEl.appendChild(UI.productRow(item, idx, {
      linkPlaceholder: "Dán link rút gọn affiliate",
      onLinkInput: function (i, v) {
        popupState.items[i].short_link = v;
        if (v) popupState.items[i].affiliate_base_url = v;
        saveBasket();
      },
      onRemove: function (i) {
        removeWithUndo(popupState.items.filter(function (_it, k) { return k !== i; }), "Đã bỏ 1 sản phẩm khỏi giỏ.");
      }
    }));
  });

  if (popupState.items[0] && window.AffiliateNicheMatcher) {
    var guess = window.AffiliateNicheMatcher.suggestNicheAndTemplate(popupState.items[0].title);
    var nicheSel = document.getElementById("niche-select");
    if (nicheSel.querySelector('option[value="' + guess.niche_id + '"]')) {
      nicheSel.value = guess.niche_id;
    }
  }
}

function renderHubLinks() {
  var listEl = document.getElementById("hub-links-list");
  var countEl = document.getElementById("hub-count");
  var q = String(document.getElementById("hub-search").value || "").trim().toLowerCase();
  var filtered = popupState.hubLinks.filter(function (link) {
    if (!q) return true;
    var hay = [
      link.name,
      link.network,
      link.base_url,
      link.commission_note,
      link.default_utm_campaign
    ].join(" ").toLowerCase();
    return hay.indexOf(q) !== -1;
  });

  countEl.textContent = String(filtered.length);
  listEl.textContent = "";

  if (!filtered.length) {
    listEl.appendChild(popupState.hubLinks.length
      ? UI.emptyState("link", "Không có link nào khớp", "Thử từ khoá ngắn hơn hoặc xoá ô tìm kiếm.")
      : UI.emptyState("cloud", "Chưa có link nào trên Hub", "Link bạn lưu từ giỏ sản phẩm sẽ hiện ở đây."));
    return;
  }

  filtered.forEach(function (link) {
    var row = UI.el("div", "prod-row");
    var meta = UI.el("div", "prod-meta");
    var title = UI.el("div", "prod-title", link.name || "Chưa có tên");
    title.title = String(link.name || "");
    meta.appendChild(title);

    var sub = UI.el("div", "prod-sub");
    sub.appendChild(UI.el("b", "", link.network || "Khác"));
    if (link.commission_note) sub.appendChild(UI.el("span", "", link.commission_note));
    var md = link.metadata && typeof link.metadata === "object" ? link.metadata : {};
    if (md.niche_id) sub.appendChild(UI.el("span", "", nicheName(md.niche_id)));
    meta.appendChild(sub);

    var url = String(link.base_url || "");
    var href = UI.safeUrl(url);
    var urlEl = UI.el(href ? "a" : "span", "prod-url", url);
    if (href) {
      urlEl.href = href;
      urlEl.target = "_blank";
      urlEl.rel = "noopener";
    }
    meta.appendChild(urlEl);
    row.appendChild(meta);

    row.appendChild(UI.iconButton("copy", "Sao chép link", function () {
      if (!url) return;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(url).then(function () {
          UI.showStatus("Đã sao chép " + url, "ok");
        }).catch(function () {
          UI.showStatus("Không sao chép được. Link là " + url, "info");
        });
      } else {
        UI.showStatus("Link là " + url, "info");
      }
    }));
    listEl.appendChild(row);
  });
}

function nicheName(id) {
  var opt = Array.prototype.find.call(byId("niche-select").options, function (o) { return o.value === id; });
  return opt ? opt.textContent : id;
}

function loadHubLinks() {
  var btn = byId("refresh-hub-btn");
  UI.setBusy(btn, true);
  chrome.runtime.sendMessage({ type: "EXT_FETCH_HUB_LINKS" }, function (resp) {
    var failed = chrome.runtime.lastError || !resp || !resp.ok;
    UI.setBusy(btn, false);
    if (failed) {
      UI.showStatus(respError(resp, "Không tải được danh sách từ Hub."), "err", connectAction());
      renderHubLinks();
      return;
    }
    popupState.hubLinks = Array.isArray(resp.links) ? resp.links : [];
    renderHubLinks();
  });
}

function connectAction() {
  return { action: { label: "Mở cài đặt", run: function () { UI.toggleSettings(true); } } };
}

function applySettingsToForm(settings) {
  if (!settings) return;
  popupState.settings = settings;
  document.getElementById("hub-url").value = settings.hubUrl || "http://127.0.0.1:19995";
  document.getElementById("ext-token").value = settings.extensionToken || "";
  document.getElementById("sub-id").value = settings.subId || "";
  document.getElementById("mode-select").value = settings.defaultMode || "create_job";
}

function loadConfigFromHub(onDone) {
  var pill = byId("conn-pill");
  chrome.runtime.sendMessage({ type: "EXT_GET_CONFIG" }, function (resp) {
    if (chrome.runtime.lastError || !resp || !resp.ok) {
      pill.className = "pill err";
      pill.textContent = "Chưa kết nối";
      if (resp && resp.settings) applySettingsToForm(resp.settings);
      populateDropdowns();
      popupState.offline = true;
      if (!popupState.items.length) renderBasket();
      // Giỏ trống thì phần hướng dẫn giữa cửa sổ đã nói đủ.
      if (popupState.items.length || onDone) UI.showStatus(
        respError(resp, "Chưa kết nối được DuzkBrowser (127.0.0.1:19995). Kiểm tra DuzkBrowser đang mở."),
        "err",
        byId("settings-panel").hidden ? connectAction() : null
      );
      return;
    }

    popupState.config = resp.config;
    applySettingsToForm(resp.settings);
    if (popupState.offline) {
      popupState.offline = false;
      renderBasket();
    }

    var n = resp.config.active_profiles || 0;
    pill.className = "pill ok";
    pill.textContent = "Đã kết nối";
    pill.title = n + " hồ sơ đang mở";
    populateDropdowns();
    if (onDone) onDone();
  });
}

document.addEventListener("DOMContentLoaded", function () {
  renderBasket();
  chrome.storage.local.get(["ac_basket"], function (data) {
    if (Array.isArray(data && data.ac_basket)) {
      popupState.items = data.ac_basket;
      renderBasket();
    }
  });

  loadConfigFromHub();

  byId("tab-basket-btn").addEventListener("click", function () { switchTab("basket"); });
  byId("tab-hub-btn").addEventListener("click", function () { switchTab("hub"); });
  byId("refresh-hub-btn").addEventListener("click", loadHubLinks);
  byId("hub-search").addEventListener("input", renderHubLinks);
  byId("toggle-settings").addEventListener("click", function () { UI.toggleSettings(); });
  byId("close-settings").addEventListener("click", function () { UI.toggleSettings(false); });

  byId("pairing-pin").addEventListener("keydown", function (ev) {
    if (ev.key === "Enter") byId("pair-pin-btn").click();
  });

  byId("pair-pin-btn").addEventListener("click", function () {
    var btn = this;
    var pin = byId("pairing-pin").value.trim();
    var hubUrl = byId("hub-url").value.trim() || "http://127.0.0.1:19995";
    UI.setBusy(btn, true);
    UI.showStatus("Đang ghép đôi với DuzkBrowser", "busy");
    chrome.runtime.sendMessage({ type: "EXT_PAIR_WITH_PIN", pin: pin, hubUrl: hubUrl }, function (resp) {
      var failed = chrome.runtime.lastError || !resp || !resp.ok;
      UI.setBusy(btn, false);
      if (failed) {
        UI.showStatus(respError(resp, "Ghép đôi thất bại. Lấy mã PIN mới rồi thử lại."), "err");
        return;
      }
      applySettingsToForm(resp.settings);
      byId("pairing-pin").value = "";
      loadConfigFromHub(function () {
        UI.toggleSettings(false);
        UI.showStatus("Đã ghép đôi với DuzkBrowser.", "ok");
      });
    });
  });

  byId("import-pairing-json-btn").addEventListener("click", function () {
    var rawJson = byId("pairing-json").value.trim();
    if (!rawJson) {
      UI.showStatus("Hãy dán chuỗi JSON ghép đôi trước.", "err");
      return;
    }
    chrome.runtime.sendMessage({ type: "EXT_IMPORT_PAIRING_JSON", rawJson: rawJson }, function (resp) {
      if (chrome.runtime.lastError || !resp || !resp.ok) {
        UI.showStatus(respError(resp, "Không nhập được chuỗi JSON này."), "err");
        return;
      }
      applySettingsToForm(resp.settings);
      byId("pairing-json").value = "";
      loadConfigFromHub(function () {
        UI.toggleSettings(false);
        UI.showStatus("Đã ghép đôi bằng chuỗi JSON.", "ok");
      });
    });
  });

  byId("save-settings").addEventListener("click", function () {
    var next = {
      hubUrl: byId("hub-url").value.trim() || "http://127.0.0.1:19995",
      extensionToken: byId("ext-token").value.trim(),
      subId: byId("sub-id").value.trim(),
      defaultMode: byId("mode-select").value
    };
    chrome.runtime.sendMessage({ type: "EXT_SAVE_SETTINGS", settings: next }, function () {
      UI.showStatus("Đã lưu cài đặt, đang kiểm tra kết nối", "busy");
      loadConfigFromHub(function () {
        UI.showStatus("Đã lưu cài đặt và kết nối được DuzkBrowser.", "ok");
      });
    });
  });

  byId("scan-page-btn").addEventListener("click", function () {
    chrome.tabs.query({ active: true, currentWindow: true }, function (tabs) {
      var tab = tabs && tabs[0];
      if (!tab) return;
      chrome.tabs.sendMessage(tab.id, { type: "CLIPPER_SCAN_PAGE" }, function (resp) {
        if (chrome.runtime.lastError || !resp || !resp.ok) {
          UI.showStatus("Trang này không quét được. Mở trang Shopee, Lazada hoặc TikTok Shop, tải lại trang rồi thử lại.", "err");
          return;
        }
        popupState.items = resp.items || [];
        saveBasket();
        renderBasket();
        if (popupState.items.length) UI.showStatus("Đã quét được " + popupState.items.length + " sản phẩm.", "ok");
        else UI.showStatus("Không thấy sản phẩm nào trên trang này. Cuộn trang cho sản phẩm hiện ra rồi quét lại.", "info");
      });
    });
  });

  byId("clear-basket-btn").addEventListener("click", function () {
    removeWithUndo([], "Đã xoá " + popupState.items.length + " sản phẩm khỏi giỏ.");
  });

  byId("send-hub-btn").addEventListener("click", function () {
    if (!popupState.items.length) {
      UI.showStatus("Giỏ đang trống. Hãy quét một trang trước.", "err");
      return;
    }
    var btn = this;
    var count = popupState.items.length;
    UI.setBusy(btn, true);
    UI.showStatus("Đang lưu " + count + " sản phẩm vào DuzkBrowser", "busy");
    chrome.runtime.sendMessage({
      type: "EXT_INGEST_ITEMS",
      mode: byId("mode-select").value,
      niche_id: byId("niche-select").value,
      items: popupState.items
    }, function (resp) {
      var failed = chrome.runtime.lastError || !resp || !resp.ok;
      UI.setBusy(btn, false);
      renderSendButton();
      if (failed) {
        UI.showStatus(respError(resp, "Chưa lưu được. Kiểm tra DuzkBrowser đang mở và đã ghép đôi."), "err", connectAction());
        return;
      }
      UI.showStatus("Đã lưu " + (resp.saved_count || count) + " sản phẩm vào DuzkBrowser.", "ok", {
        action: { label: "Xem link đã lưu", run: function () { switchTab("hub"); } }
      });
    });
  });
});
