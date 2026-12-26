"use strict";

var popupState = {
  items: [],
  hubLinks: [],
  config: null,
  settings: null,
  activeTab: "basket"
};

function showStatus(text, isErr) {
  var box = document.getElementById("status-box");
  box.style.display = "block";
  box.style.borderColor = isErr ? "#be123c" : "#059669";
  box.style.color = isErr ? "#fda4af" : "#a7f3d0";
  box.textContent = String(text || "");
}

function safeImageUrl(rawUrl) {
  try {
    var u = new URL(String(rawUrl || ""));
    if (u.protocol === "https:" || u.protocol === "http:") return u.toString();
  } catch (_e) {}
  return "";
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
  popupState.activeTab = tabName === "hub" ? "hub" : "basket";
  var basketBtn = document.getElementById("tab-basket-btn");
  var hubBtn = document.getElementById("tab-hub-btn");
  var basketView = document.getElementById("view-basket");
  var hubView = document.getElementById("view-hub");

  if (popupState.activeTab === "hub") {
    basketBtn.classList.remove("active");
    hubBtn.classList.add("active");
    basketView.style.display = "none";
    hubView.style.display = "block";
    loadHubLinks();
  } else {
    hubBtn.classList.remove("active");
    basketBtn.classList.add("active");
    hubView.style.display = "none";
    basketView.style.display = "block";
  }
}

function renderBasket() {
  var listEl = document.getElementById("items-list");
  document.getElementById("item-count").textContent = String(popupState.items.length);
  listEl.textContent = "";

  if (!popupState.items.length) {
    var empty = document.createElement("div");
    empty.style.color = "#64748b";
    empty.style.textAlign = "center";
    empty.style.padding = "18px 8px";
    empty.textContent = 'Mở trang shopee.vn, affiliate.shopee.vn, lazada.vn hoặc tiktok.com rồi bấm "Quét SP Trang Hiện Tại".';
    listEl.appendChild(empty);
    return;
  }

  popupState.items.forEach(function (item, idx) {
    var row = document.createElement("div");
    row.className = "prod-row";

    var imgUrl = safeImageUrl(item.image_urls && item.image_urls[0]);
    var img = document.createElement("img");
    if (imgUrl) img.src = imgUrl;
    img.alt = "";
    row.appendChild(img);

    var meta = document.createElement("div");
    meta.className = "prod-meta";

    var titleDiv = document.createElement("div");
    titleDiv.className = "prod-title";
    titleDiv.title = String(item.title || "");
    titleDiv.textContent = String(item.title || "");
    meta.appendChild(titleDiv);

    var priceTxt = item.price != null ? Number(item.price).toLocaleString("vi-VN") + "đ" : "N/A";
    var commTxt = item.commission_rate != null ? ((item.commission_rate * 100).toFixed(1) + "%") : "?%";
    var subParts = [priceTxt, "HH " + commTxt];
    if (item.sales_volume != null) {
      subParts.push("Bán " + Number(item.sales_volume).toLocaleString("vi-VN"));
    }
    var subDiv = document.createElement("div");
    subDiv.className = "prod-sub";
    subDiv.textContent = subParts.join(" · ");
    meta.appendChild(subDiv);

    var inp = document.createElement("input");
    inp.className = "shortlink-input";
    inp.type = "text";
    inp.placeholder = "Link rút gọn affiliate (dán vào đây)";
    inp.value = String(item.short_link || "");
    inp.addEventListener("input", function () {
      var v = inp.value.trim();
      popupState.items[idx].short_link = v;
      if (v) popupState.items[idx].affiliate_base_url = v;
      chrome.storage.local.set({ ac_basket: popupState.items });
    });
    meta.appendChild(inp);
    row.appendChild(meta);

    var delBtn = document.createElement("button");
    delBtn.className = "btn btn-ghost";
    delBtn.style.flex = "0 0 auto";
    delBtn.style.padding = "3px 6px";
    delBtn.textContent = "✕";
    delBtn.addEventListener("click", function () {
      popupState.items.splice(idx, 1);
      chrome.storage.local.set({ ac_basket: popupState.items });
      renderBasket();
    });
    row.appendChild(delBtn);

    listEl.appendChild(row);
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
    var empty = document.createElement("div");
    empty.style.color = "#64748b";
    empty.style.textAlign = "center";
    empty.style.padding = "18px 8px";
    empty.textContent = popupState.hubLinks.length
      ? "Không có link nào khớp từ khóa."
      : "Chưa có link Affiliate nào trên Hub (hoặc bấm 🔄 Tải từ Hub).";
    listEl.appendChild(empty);
    return;
  }

  filtered.forEach(function (link) {
    var row = document.createElement("div");
    row.className = "prod-row";

    var meta = document.createElement("div");
    meta.className = "prod-meta";

    var titleDiv = document.createElement("div");
    titleDiv.className = "prod-title";
    titleDiv.title = String(link.name || "");
    titleDiv.textContent = String(link.name || "Offer");
    meta.appendChild(titleDiv);

    var infoParts = [String(link.network || "Khác")];
    if (link.commission_note) infoParts.push(String(link.commission_note));
    var md = link.metadata && typeof link.metadata === "object" ? link.metadata : {};
    if (md.niche_id) infoParts.push("Ngách: " + md.niche_id);

    var subDiv = document.createElement("div");
    subDiv.className = "prod-sub";
    subDiv.textContent = infoParts.join(" · ");
    meta.appendChild(subDiv);

    var urlDiv = document.createElement("div");
    urlDiv.className = "prod-sub";
    urlDiv.style.color = "#60a5fa";
    urlDiv.textContent = String(link.base_url || "");
    meta.appendChild(urlDiv);

    row.appendChild(meta);

    var copyBtn = document.createElement("button");
    copyBtn.className = "btn btn-ghost";
    copyBtn.style.flex = "0 0 auto";
    copyBtn.style.padding = "4px 7px";
    copyBtn.textContent = "📋";
    copyBtn.title = "Sao chép URL";
    copyBtn.addEventListener("click", function () {
      var u = String(link.base_url || "");
      if (!u) return;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(u).then(function () {
          showStatus("Đã copy link: " + u, false);
        }).catch(function () {
          showStatus("Link: " + u, false);
        });
      } else {
        showStatus("Link: " + u, false);
      }
    });
    row.appendChild(copyBtn);

    listEl.appendChild(row);
  });
}

function loadHubLinks() {
  chrome.runtime.sendMessage({ type: "EXT_FETCH_HUB_LINKS" }, function (resp) {
    if (chrome.runtime.lastError || !resp || !resp.ok) {
      var errMsg = (resp && resp.error) || (chrome.runtime.lastError && chrome.runtime.lastError.message) || "Không tải được danh sách từ Hub.";
      showStatus(errMsg, true);
      renderHubLinks();
      return;
    }
    popupState.hubLinks = Array.isArray(resp.links) ? resp.links : [];
    renderHubLinks();
    showStatus("Đã tải " + popupState.hubLinks.length + " link Affiliate từ Hub.", false);
  });
}

function applySettingsToForm(settings) {
  if (!settings) return;
  popupState.settings = settings;
  document.getElementById("hub-url").value = settings.hubUrl || "http://127.0.0.1:19995";
  document.getElementById("ext-token").value = settings.extensionToken || "";
  document.getElementById("sub-id").value = settings.subId || "";
  document.getElementById("mode-select").value = settings.defaultMode || "create_job";
}

function loadConfigFromHub() {
  var pill = document.getElementById("conn-pill");
  chrome.runtime.sendMessage({ type: "EXT_GET_CONFIG" }, function (resp) {
    if (chrome.runtime.lastError || !resp || !resp.ok) {
      pill.className = "pill err";
      pill.textContent = "API chưa kết nối";
      if (resp && resp.settings) {
        applySettingsToForm(resp.settings);
      }
      populateDropdowns();
      showStatus((resp && resp.error) || "Chưa kết nối được DuzkBrowser API (127.0.0.1:19995).", true);
      return;
    }

    popupState.config = resp.config;
    applySettingsToForm(resp.settings);

    pill.className = "pill ok";
    pill.textContent = "DuzkBrowser Online · " + (resp.config.active_profiles || 0) + " đang mở";
    populateDropdowns();
  });
}

document.addEventListener("DOMContentLoaded", function () {
  chrome.storage.local.get(["ac_basket"], function (data) {
    if (Array.isArray(data && data.ac_basket)) {
      popupState.items = data.ac_basket;
      renderBasket();
    }
  });

  loadConfigFromHub();

  document.getElementById("tab-basket-btn").addEventListener("click", function () {
    switchTab("basket");
  });

  document.getElementById("tab-hub-btn").addEventListener("click", function () {
    switchTab("hub");
  });

  document.getElementById("refresh-hub-btn").addEventListener("click", function () {
    loadHubLinks();
  });

  document.getElementById("hub-search").addEventListener("input", function () {
    renderHubLinks();
  });

  document.getElementById("toggle-settings").addEventListener("click", function () {
    var p = document.getElementById("settings-panel");
    p.style.display = p.style.display === "none" ? "block" : "none";
  });

  document.getElementById("pair-pin-btn").addEventListener("click", function () {
    var pin = document.getElementById("pairing-pin").value.trim();
    var hubUrl = document.getElementById("hub-url").value.trim() || "http://127.0.0.1:19995";
    showStatus("Đang ghép đôi với DuzkBrowser Hub...", false);
    chrome.runtime.sendMessage({ type: "EXT_PAIR_WITH_PIN", pin: pin, hubUrl: hubUrl }, function (resp) {
      if (chrome.runtime.lastError || !resp || !resp.ok) {
        showStatus((resp && resp.error) || "Ghép đôi PIN thất bại.", true);
        return;
      }
      applySettingsToForm(resp.settings);
      document.getElementById("pairing-pin").value = "";
      showStatus("✔ Ghép đôi PIN thành công! Đã lưu token kết nối Hub.", false);
      loadConfigFromHub();
    });
  });

  document.getElementById("import-pairing-json-btn").addEventListener("click", function () {
    var rawJson = document.getElementById("pairing-json").value.trim();
    if (!rawJson) {
      showStatus("Hãy dán chuỗi JSON ghép đôi trước.", true);
      return;
    }
    chrome.runtime.sendMessage({ type: "EXT_IMPORT_PAIRING_JSON", rawJson: rawJson }, function (resp) {
      if (chrome.runtime.lastError || !resp || !resp.ok) {
        showStatus((resp && resp.error) || "Nhập JSON ghép đôi thất bại.", true);
        return;
      }
      applySettingsToForm(resp.settings);
      document.getElementById("pairing-json").value = "";
      showStatus("✔ Đã nhập cấu hình ghép đôi từ JSON!", false);
      loadConfigFromHub();
    });
  });

  document.getElementById("save-settings").addEventListener("click", function () {
    var next = {
      hubUrl: document.getElementById("hub-url").value.trim() || "http://127.0.0.1:19995",
      extensionToken: document.getElementById("ext-token").value.trim(),
      subId: document.getElementById("sub-id").value.trim(),
      defaultMode: document.getElementById("mode-select").value
    };
    chrome.runtime.sendMessage({ type: "EXT_SAVE_SETTINGS", settings: next }, function () {
      showStatus("Đã lưu cấu hình. Đang kiểm tra DuzkBrowser API...", false);
      loadConfigFromHub();
    });
  });

  document.getElementById("scan-page-btn").addEventListener("click", function () {
    chrome.tabs.query({ active: true, currentWindow: true }, function (tabs) {
      var tab = tabs && tabs[0];
      if (!tab) return;
      chrome.tabs.sendMessage(tab.id, { type: "CLIPPER_SCAN_PAGE" }, function (resp) {
        if (chrome.runtime.lastError || !resp || !resp.ok) {
          showStatus("Hãy mở trang Shopee, Lazada hoặc TikTok Shop trước.", true);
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
      showStatus("Giỏ đang trống. Hãy bấm 'Quét SP Trang Hiện Tại' trước.", true);
      return;
    }
    var mode = document.getElementById("mode-select").value;
    var nicheId = document.getElementById("niche-select").value;

    showStatus("Đang lưu " + popupState.items.length + " SP vào DuzkBrowser...", false);
    chrome.runtime.sendMessage({
      type: "EXT_INGEST_ITEMS",
      mode: mode,
      niche_id: nicheId,
      items: popupState.items
    }, function (resp) {
      if (chrome.runtime.lastError || !resp || !resp.ok) {
        showStatus((resp && resp.error) || "Lưu thất bại. Kiểm tra Bearer Token và Local API.", true);
        return;
      }
      showStatus("✔ Đã lưu " + (resp.saved_count || popupState.items.length) + " sản phẩm vào DuzkBrowser Affiliate & Content!", false);
    });
  });
});
