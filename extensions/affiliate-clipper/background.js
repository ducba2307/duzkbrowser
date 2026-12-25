"use strict";

var DEFAULT_SETTINGS = {
  hubUrl: "http://127.0.0.1:19995",
  extensionToken: "",
  subId: "",
  defaultMode: "create_job"
};

function isLoopbackApiUrl(rawUrl) {
  try {
    var parsed = new URL(String(rawUrl || ""));
    if (parsed.protocol !== "http:") return false;
    return parsed.hostname === "127.0.0.1" || parsed.hostname === "localhost";
  } catch (_e) {
    return false;
  }
}

function getSettings() {
  return new Promise(function (resolve) {
    chrome.storage.local.get(["ac_settings"], function (data) {
      var stored = (data && data.ac_settings) || {};
      var merged = Object.assign({}, DEFAULT_SETTINGS, stored);
      if (!isLoopbackApiUrl(merged.hubUrl)) {
        merged.hubUrl = DEFAULT_SETTINGS.hubUrl;
      }
      resolve(merged);
    });
  });
}

function saveSettings(partial) {
  return getSettings().then(function (cur) {
    var next = Object.assign({}, cur, partial || {});
    if (!isLoopbackApiUrl(next.hubUrl)) {
      next.hubUrl = DEFAULT_SETTINGS.hubUrl;
    }
    return new Promise(function (resolve) {
      chrome.storage.local.set({ ac_settings: next }, function () {
        resolve(next);
      });
    });
  });
}

function requireBearerToken(settings) {
  var token = String((settings && settings.extensionToken) || "").trim();
  if (!token) {
    return Promise.reject(
      new Error("Chưa cấu hình Bearer Token. Hãy copy Token từ DuzkBrowser > Local API và dán vào ⚙️.")
    );
  }
  return Promise.resolve(settings);
}

function checkApiHealth(settings) {
  var base = String(settings.hubUrl || DEFAULT_SETTINGS.hubUrl).replace(/\/+$/, "");
  return fetch(base + "/api/v2/health", {
    method: "GET",
    headers: { "Authorization": "Bearer " + settings.extensionToken }
  }).then(function (resp) {
    return resp.json().then(function (data) {
      if (!resp.ok || !data || data.ok === false) {
        throw new Error((data && data.error) || ("HTTP " + resp.status));
      }
      return data;
    });
  });
}

function mapPlatformLabel(item) {
  var p = String((item && item.platform) || "").toLowerCase();
  if (p.indexOf("tiktok") !== -1) return "TikTok";
  if (p.indexOf("youtube") !== -1) return "YouTube";
  if (p.indexOf("facebook") !== -1) return "Facebook";
  return "Chung";
}

function mapNetworkLabel(item) {
  var p = String((item && item.platform) || "").toLowerCase();
  if (p.indexOf("tiktok") !== -1) return "TikTok Shop";
  var url = String((item && (item.short_link || item.affiliate_base_url || item.product_url)) || "").toLowerCase();
  if (url.indexOf("tiktok") !== -1) return "TikTok Shop";
  if (url.indexOf("shopee") !== -1) return "Shopee";
  return "Khác";
}

function clipItemToDuzk(item, settings, opts) {
  var base = String(settings.hubUrl || DEFAULT_SETTINGS.hubUrl).replace(/\/+$/, "");
  var targetUrl = String(item.short_link || item.affiliate_base_url || item.product_url || "").trim();
  var notesParts = [];
  if (item.price != null) notesParts.push("Giá: " + item.price);
  if (item.commission_rate != null) notesParts.push("HH: " + (Number(item.commission_rate) * 100).toFixed(1) + "%");
  if (Array.isArray(item.product_facts) && item.product_facts.length) {
    notesParts.push(item.product_facts.slice(0, 3).join(" | "));
  }
  var body = {
    name: String(item.title || "Sản phẩm Affiliate").trim(),
    network: mapNetworkLabel(item),
    platform: mapPlatformLabel(item),
    base_url: targetUrl,
    affiliate_url: String(item.short_link || item.affiliate_base_url || "").trim(),
    default_utm_campaign: String((opts && opts.sub_id) || settings.subId || "").trim(),
    commission_note: notesParts.join(" · "),
    also_save_content: (opts && opts.mode) !== "save_only"
  };

  return fetch(base + "/api/v2/affiliate/clip", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "Authorization": "Bearer " + settings.extensionToken
    },
    body: JSON.stringify(body)
  }).then(function (resp) {
    return resp.json().then(function (data) {
      if (!resp.ok || !data || data.ok === false) {
        throw new Error((data && data.error) || ("HTTP " + resp.status));
      }
      return data;
    });
  });
}

chrome.runtime.onMessage.addListener(function (msg, _sender, sendResponse) {
  if (!msg || !msg.type) return;

  if (msg.type === "EXT_GET_CONFIG") {
    getSettings()
      .then(requireBearerToken)
      .then(function (s) {
        return checkApiHealth(s).then(function (health) {
          sendResponse({ ok: true, config: health, settings: s });
        });
      })
      .catch(function (err) {
        getSettings().then(function (s) {
          sendResponse({ ok: false, error: err.message, settings: s });
        });
      });
    return true;
  }

  if (msg.type === "EXT_SAVE_SETTINGS") {
    saveSettings(msg.settings).then(function (saved) {
      sendResponse({ ok: true, settings: saved });
    });
    return true;
  }

  if (msg.type === "EXT_INGEST_ITEMS" || msg.type === "EXT_QUICK_SEND_SINGLE" || msg.type === "EXT_QUICK_SEND_BATCH") {
    getSettings()
      .then(requireBearerToken)
      .then(function (s) {
        var items = Array.isArray(msg.items) ? msg.items : (msg.item ? [msg.item] : []);
        if (!items.length) {
          throw new Error("Chưa có sản phẩm nào để gửi.");
        }
        return Promise.all(
          items.map(function (item) {
            return clipItemToDuzk(item, s, {
              mode: msg.mode || s.defaultMode,
              sub_id: msg.sub_id
            });
          })
        ).then(function (results) {
          sendResponse({
            ok: true,
            hub_url: s.hubUrl || DEFAULT_SETTINGS.hubUrl,
            saved_count: results.length,
            results: results
          });
        });
      })
      .catch(function (err) {
        sendResponse({ ok: false, error: err.message });
      });
    return true;
  }
});
