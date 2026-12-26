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
    return (
      parsed.hostname === "127.0.0.1" ||
      parsed.hostname === "localhost" ||
      parsed.hostname === "[::1]" ||
      parsed.hostname === "::1"
    );
  } catch (_e) {
    return false;
  }
}

function normalizeHubUrl(rawUrl) {
  var trimmed = String(rawUrl || "").trim().replace(/\/+$/, "");
  return isLoopbackApiUrl(trimmed) ? trimmed : DEFAULT_SETTINGS.hubUrl;
}

function getSettings() {
  return new Promise(function (resolve) {
    chrome.storage.local.get(["ac_settings"], function (data) {
      var stored = (data && data.ac_settings) || {};
      var merged = Object.assign({}, DEFAULT_SETTINGS, stored);
      merged.hubUrl = normalizeHubUrl(merged.hubUrl);
      resolve(merged);
    });
  });
}

function saveSettings(partial) {
  return getSettings().then(function (cur) {
    var next = Object.assign({}, cur, partial || {});
    next.hubUrl = normalizeHubUrl(next.hubUrl);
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
      new Error("Chưa ghép đôi hoặc thiếu Bearer Token. Nhập mã PIN 6 số hoặc dán JSON ghép đôi từ DuzkBrowser > Local API.")
    );
  }
  return Promise.resolve(settings);
}

function checkApiHealth(settings) {
  var base = normalizeHubUrl(settings && settings.hubUrl);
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

function pairWithPin(pin, hubUrl) {
  var cleanPin = String(pin || "").replace(/[\s-]+/g, "").trim();
  if (!/^\d{6}$/.test(cleanPin)) {
    return Promise.reject(new Error("Mã PIN ghép đôi phải gồm đúng 6 chữ số."));
  }
  var base = normalizeHubUrl(hubUrl);
  return fetch(base + "/api/v2/affiliate/pair", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pin: cleanPin })
  }).then(function (resp) {
    return resp.json().catch(function () { return {}; }).then(function (data) {
      if (!resp.ok || !data || data.ok === false) {
        throw new Error((data && data.error) || ("Ghép đôi thất bại (HTTP " + resp.status + ")"));
      }
      var resolvedUrl = normalizeHubUrl(data.hubUrl || data.hub_url || base);
      var resolvedToken = String(data.extensionToken || data.extension_token || data.token || "").trim();
      if (!resolvedToken) {
        throw new Error("Hub không trả về extensionToken hợp lệ.");
      }
      return saveSettings({
        hubUrl: resolvedUrl,
        extensionToken: resolvedToken
      }).then(function (saved) {
        return checkApiHealth(saved).catch(function () { return null; }).then(function (health) {
          return { settings: saved, config: health, pairing: data };
        });
      });
    });
  });
}

function importPairingJson(rawInput) {
  var parsed = null;
  if (rawInput && typeof rawInput === "object") {
    parsed = rawInput;
  } else {
    try {
      parsed = JSON.parse(String(rawInput || "").trim());
    } catch (_e) {
      return Promise.reject(new Error("JSON ghép đôi không hợp lệ."));
    }
  }
  if (!parsed || typeof parsed !== "object") {
    return Promise.reject(new Error("JSON ghép đôi phải là một object."));
  }
  var rawHub = parsed.hubUrl || parsed.hub_url || parsed.apiUrl || parsed.url || DEFAULT_SETTINGS.hubUrl;
  if (!isLoopbackApiUrl(rawHub)) {
    return Promise.reject(new Error("hubUrl phải là địa chỉ loopback http://127.0.0.1 hoặc http://localhost."));
  }
  var token = String(parsed.extensionToken || parsed.extension_token || parsed.token || "").trim();
  if (!token) {
    return Promise.reject(new Error("JSON thiếu extensionToken / token."));
  }
  var update = {
    hubUrl: normalizeHubUrl(rawHub),
    extensionToken: token
  };
  if (parsed.subId != null || parsed.sub_id != null) {
    update.subId = String(parsed.subId != null ? parsed.subId : parsed.sub_id).trim();
  }
  return saveSettings(update).then(function (saved) {
    return checkApiHealth(saved).catch(function () { return null; }).then(function (health) {
      return { settings: saved, config: health };
    });
  });
}

function fetchHubLinks(settings, opts) {
  var base = normalizeHubUrl(settings && settings.hubUrl);
  var query = "";
  if (opts && opts.network) {
    query = "?network=" + encodeURIComponent(String(opts.network));
  }
  return fetch(base + "/api/v2/affiliate/links" + query, {
    method: "GET",
    headers: { "Authorization": "Bearer " + settings.extensionToken }
  }).then(function (resp) {
    return resp.json().catch(function () { return {}; }).then(function (data) {
      if (!resp.ok || !data || data.ok === false) {
        throw new Error((data && data.error) || ("HTTP " + resp.status));
      }
      var links = Array.isArray(data.links) ? data.links : (Array.isArray(data.items) ? data.items : []);
      return { ok: true, links: links, count: links.length };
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

function buildClipMetadata(item, opts) {
  var nicheId = String((opts && opts.niche_id) || (item && item.niche_id) || "").trim();
  var templateId = String((opts && opts.template_id) || (item && item.template_id) || "").trim();
  var price = (item && item.price != null) ? item.price : null;
  var commRate = (item && item.commission_rate != null) ? item.commission_rate : null;
  var salesVol = (item && item.sales_volume != null) ? item.sales_volume : null;
  var imageUrls = (item && Array.isArray(item.image_urls)) ? item.image_urls.slice(0, 12) : [];
  var videoUrls = (item && Array.isArray(item.video_urls)) ? item.video_urls.slice(0, 6) : [];
  var productFacts = (item && Array.isArray(item.product_facts)) ? item.product_facts.slice(0, 12) : [];
  var externalId = String((item && item.external_id) || "").trim();

  return {
    niche_id: nicheId,
    template_id: templateId,
    price: price,
    commission_rate: commRate,
    sales_volume: salesVol,
    image_urls: imageUrls,
    video_urls: videoUrls,
    product_facts: productFacts,
    external_id: externalId,
    shop_id: String((item && item.shop_id) || "").trim(),
    product_url: String((item && item.product_url) || "").trim(),
    short_link: String((item && item.short_link) || "").trim(),
    source_platform: String((item && item.platform) || "").trim()
  };
}

function clipItemToDuzk(item, settings, opts) {
  var base = normalizeHubUrl(settings && settings.hubUrl);
  var targetUrl = String(item.short_link || item.affiliate_base_url || item.product_url || "").trim();
  var notesParts = [];
  if (item.price != null) notesParts.push("Giá: " + item.price);
  if (item.commission_rate != null) notesParts.push("HH: " + (Number(item.commission_rate) * 100).toFixed(1) + "%");
  if (item.sales_volume != null) notesParts.push("Đã bán: " + item.sales_volume);
  if (Array.isArray(item.product_facts) && item.product_facts.length) {
    notesParts.push(item.product_facts.slice(0, 3).join(" | "));
  }
  var meta = buildClipMetadata(item, opts);
  var body = {
    name: String(item.title || "Sản phẩm Affiliate").trim(),
    network: mapNetworkLabel(item),
    platform: mapPlatformLabel(item),
    base_url: targetUrl,
    affiliate_url: String(item.short_link || item.affiliate_base_url || "").trim(),
    product_url: meta.product_url,
    short_link: meta.short_link,
    default_utm_campaign: String((opts && opts.sub_id) || settings.subId || "").trim(),
    commission_note: notesParts.join(" · "),
    also_save_content: (opts && opts.mode) !== "save_only",
    niche_id: meta.niche_id,
    template_id: meta.template_id,
    price: meta.price,
    commission_rate: meta.commission_rate,
    sales_volume: meta.sales_volume,
    image_urls: meta.image_urls,
    video_urls: meta.video_urls,
    product_facts: meta.product_facts,
    external_id: meta.external_id,
    metadata: meta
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

  if (msg.type === "EXT_PAIR_WITH_PIN") {
    getSettings()
      .then(function (s) {
        return pairWithPin(msg.pin, msg.hubUrl || s.hubUrl);
      })
      .then(function (res) {
        sendResponse({ ok: true, settings: res.settings, config: res.config, pairing: res.pairing });
      })
      .catch(function (err) {
        sendResponse({ ok: false, error: err.message });
      });
    return true;
  }

  if (msg.type === "EXT_IMPORT_PAIRING_JSON") {
    importPairingJson(msg.rawJson || msg.pairing)
      .then(function (res) {
        sendResponse({ ok: true, settings: res.settings, config: res.config });
      })
      .catch(function (err) {
        sendResponse({ ok: false, error: err.message });
      });
    return true;
  }

  if (msg.type === "EXT_FETCH_HUB_LINKS") {
    getSettings()
      .then(requireBearerToken)
      .then(function (s) {
        return fetchHubLinks(s, { network: msg.network });
      })
      .then(function (res) {
        sendResponse(res);
      })
      .catch(function (err) {
        sendResponse({ ok: false, error: err.message });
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
              sub_id: msg.sub_id,
              niche_id: msg.niche_id,
              template_id: msg.template_id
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
