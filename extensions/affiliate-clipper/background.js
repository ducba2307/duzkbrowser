"use strict";

var DEFAULT_SETTINGS = {
  hubUrl: "http://127.0.0.1:8000",
  extensionToken: "",
  subId: "",
  defaultMode: "create_job",
  autoDownloadMedia: true
};

function getSettings() {
  return new Promise(function (resolve) {
    chrome.storage.local.get(["ac_settings"], function (data) {
      resolve(Object.assign({}, DEFAULT_SETTINGS, (data && data.ac_settings) || {}));
    });
  });
}

function saveSettings(partial) {
  return getSettings().then(function (cur) {
    var next = Object.assign({}, cur, partial || {});
    return new Promise(function (resolve) {
      chrome.storage.local.set({ ac_settings: next }, function () {
        resolve(next);
      });
    });
  });
}

function ensureToken(settings) {
  if (settings && settings.extensionToken) {
    return Promise.resolve(settings);
  }
  var base = String((settings && settings.hubUrl) || DEFAULT_SETTINGS.hubUrl).replace(/\/+$/, "");
  var candidates = [base];
  if (base.indexOf("127.0.0.1") !== -1) {
    candidates.push(base.replace("127.0.0.1", "localhost"));
  } else if (base.indexOf("localhost") !== -1) {
    candidates.push(base.replace("localhost", "127.0.0.1"));
  }

  function tryIdx(idx) {
    if (idx >= candidates.length) {
      return Promise.reject(new Error("Không kết nối được tới Hub (127.0.0.1:8000 hoặc localhost:8000)."));
    }
    var target = candidates[idx];
    return fetch(target + "/api/auto/extension/handshake", { method: "GET" })
      .then(function (resp) {
        if (!resp.ok) throw new Error("Handshake HTTP " + resp.status);
        return resp.json();
      })
      .then(function (data) {
        if (!data || !data.extension_token) {
          throw new Error("Không lấy được Extension Token tự động từ Hub.");
        }
        return saveSettings({ hubUrl: target, extensionToken: data.extension_token });
      })
      .catch(function () {
        return tryIdx(idx + 1);
      });
  }

  return tryIdx(0);
}

function toShopeeImageUrl(val) {
  if (!val || typeof val !== "string") return "";
  var s = val.trim();
  if (!s) return "";
  if (/^https?:\/\//i.test(s)) return s;
  return "https://down-vn.img.susercontent.com/file/" + s;
}

function mergeDeepMediaIntoItem(item, pdpJson, ratingsJson) {
  var out = Object.assign({}, item);
  var imgs = Array.isArray(out.image_urls) ? out.image_urls.slice() : [];
  var vids = Array.isArray(out.video_urls) ? out.video_urls.slice() : [];
  var facts = Array.isArray(out.product_facts) ? out.product_facts.slice() : [];

  var pdpRoot = (pdpJson && (pdpJson.data || pdpJson)) || {};
  var pItem = pdpRoot.item || pdpRoot;
  if (pItem && typeof pItem === "object") {
    var rawImgs = pItem.images || (pdpRoot.product_images && pdpRoot.product_images.images) || [];
    if (Array.isArray(rawImgs)) {
      rawImgs.forEach(function (im) {
        var u = toShopeeImageUrl(im);
        if (u && imgs.indexOf(u) === -1) imgs.push(u);
      });
    }
    var vlist = pItem.video_info_list || (pdpRoot.product_images && pdpRoot.product_images.video && [pdpRoot.product_images.video]) || [];
    if (Array.isArray(vlist)) {
      vlist.forEach(function (vo) {
        var u = (vo && vo.default_format && vo.default_format.url) || (vo && vo.url) || "";
        if (!u && vo && Array.isArray(vo.formats) && vo.formats.length) u = vo.formats[0].url || "";
        if (u && vids.indexOf(u) === -1) vids.push(u);
      });
    }
    if (pItem.item_rating && pItem.item_rating.rating_star) {
      out.rating = Number(Number(pItem.item_rating.rating_star).toFixed(2));
    }
    if (pItem.historical_sold && !out.sales_volume) {
      out.sales_volume = pItem.historical_sold;
    }
    if (Array.isArray(pItem.attributes)) {
      pItem.attributes.slice(0, 6).forEach(function (attr) {
        if (attr && attr.name && attr.value) {
          var factStr = attr.name + ": " + attr.value;
          if (facts.indexOf(factStr) === -1) facts.push(factStr);
        }
      });
    }
    if (pItem.description && typeof pItem.description === "string") {
      var snippet = pItem.description.replace(/\s+/g, " ").trim().slice(0, 240);
      if (snippet && facts.indexOf(snippet) === -1) facts.push(snippet);
    }
  }

  var rRoot = (ratingsJson && (ratingsJson.data || ratingsJson)) || {};
  if (Array.isArray(rRoot.ratings)) {
    rRoot.ratings.forEach(function (rt) {
      if (!rt) return;
      if (Array.isArray(rt.images)) {
        rt.images.forEach(function (im) {
          var u = toShopeeImageUrl(im);
          if (u && imgs.indexOf(u) === -1) imgs.push(u);
        });
      }
      if (Array.isArray(rt.videos)) {
        rt.videos.forEach(function (vo) {
          var u = (vo && vo.url) || (vo && vo.mms_data && vo.mms_data.formats && vo.mms_data.formats[0] && vo.mms_data.formats[0].url) || "";
          if (u && vids.indexOf(u) === -1) vids.push(u);
        });
      }
    });
  }

  out.image_urls = imgs.slice(0, 8);
  out.video_urls = vids.slice(0, 4);
  out.product_facts = facts.slice(0, 8);
  return out;
}

function findShopeeTab() {
  return new Promise(function (resolve) {
    chrome.tabs.query({ url: ["https://shopee.vn/*"] }, function (tabs) {
      resolve(tabs && tabs.length ? tabs[0] : null);
    });
  });
}

function fetchPdpFromTab(tabId, shopId, itemId) {
  return new Promise(function (resolve) {
    var timer = setTimeout(function () { resolve(null); }, 4500);
    chrome.tabs.sendMessage(tabId, {
      type: "CLIPPER_FETCH_PDP_IN_TAB",
      shopId: shopId,
      itemId: itemId
    }, function (resp) {
      clearTimeout(timer);
      if (chrome.runtime.lastError || !resp || !resp.ok) {
        resolve(null);
        return;
      }
      resolve(resp);
    });
  });
}

function enrichItemViaShopeeTab(item) {
  if (!item || !item.external_id || !/^\d+$/.test(String(item.external_id))) {
    return Promise.resolve(item);
  }
  return findShopeeTab().then(function (tab) {
    if (tab && item.shop_id) {
      return fetchPdpFromTab(tab.id, item.shop_id, item.external_id).then(function (resp) {
        return resp ? mergeDeepMediaIntoItem(item, resp.pdp, resp.ratings) : item;
      });
    }
    if (!item.product_url || item.product_url.indexOf("shopee.vn") === -1) {
      return item;
    }
    // No shopee.vn tab open yet: silently open product tab in background briefly, capture, close
    return new Promise(function (resolve) {
      chrome.tabs.create({ url: item.product_url, active: false }, function (bgTab) {
        if (chrome.runtime.lastError || !bgTab || !bgTab.id) {
          resolve(item);
          return;
        }
        var closed = false;
        function cleanup(resItem) {
          if (!closed) {
            closed = true;
            chrome.tabs.remove(bgTab.id, function () { void chrome.runtime.lastError; });
          }
          resolve(resItem);
        }
        var guard = setTimeout(function () { cleanup(item); }, 5000);
        function onUpdated(tid, info) {
          if (tid !== bgTab.id || info.status !== "complete") return;
          chrome.tabs.onUpdated.removeListener(onUpdated);
          setTimeout(function () {
            if (item.shop_id) {
              fetchPdpFromTab(bgTab.id, item.shop_id, item.external_id).then(function (resp) {
                clearTimeout(guard);
                cleanup(resp ? mergeDeepMediaIntoItem(item, resp.pdp, resp.ratings) : item);
              });
            } else {
              chrome.tabs.sendMessage(bgTab.id, { type: "CLIPPER_SCAN_PAGE" }, function (scanResp) {
                clearTimeout(guard);
                if (!chrome.runtime.lastError && scanResp && scanResp.ok && scanResp.items && scanResp.items[0]) {
                  var extra = scanResp.items[0];
                  cleanup(Object.assign({}, item, {
                    image_urls: extra.image_urls && extra.image_urls.length ? extra.image_urls : item.image_urls,
                    video_urls: extra.video_urls && extra.video_urls.length ? extra.video_urls : item.video_urls,
                    product_facts: extra.product_facts && extra.product_facts.length ? extra.product_facts : item.product_facts
                  }));
                } else {
                  cleanup(item);
                }
              });
            }
          }, 700);
        }
        chrome.tabs.onUpdated.addListener(onUpdated);
      });
    });
  });
}

function fetchHubConfig(settings) {
  var base = String(settings.hubUrl || DEFAULT_SETTINGS.hubUrl).replace(/\/+$/, "");
  return fetch(base + "/api/auto/extension/config", {
    method: "GET",
    headers: { "X-Extension-Token": settings.extensionToken || "" }
  }).then(function (resp) {
    return resp.json().then(function (data) {
      if (!resp.ok) {
        throw new Error((data && data.detail) || ("HTTP " + resp.status));
      }
      return data;
    });
  });
}

function postIngestToHub(payload, settings) {
  var base = String(settings.hubUrl || DEFAULT_SETTINGS.hubUrl).replace(/\/+$/, "");
  return fetch(base + "/api/auto/extension/ingest", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Extension-Token": settings.extensionToken || ""
    },
    body: JSON.stringify(payload)
  }).then(function (resp) {
    return resp.json().then(function (data) {
      if (!resp.ok) {
        throw new Error((data && data.detail) || ("HTTP " + resp.status));
      }
      return data;
    });
  });
}

chrome.runtime.onInstalled.addListener(function () {
  getSettings().then(ensureToken).catch(function () {});
});

if (chrome.runtime.onStartup) {
  chrome.runtime.onStartup.addListener(function () {
    getSettings().then(ensureToken).catch(function () {});
  });
}

chrome.runtime.onMessage.addListener(function (msg, _sender, sendResponse) {
  if (!msg || !msg.type) return;

  if (msg.type === "EXT_SHORTLINK_CAPTURED" && msg.shortlink) {
    chrome.storage.local.set({ ac_last_shortlink: msg.shortlink }).catch(function () {});
    sendResponse({ ok: true });
    return;
  }

  if (msg.type === "EXT_GET_CONFIG") {
    getSettings()
      .then(ensureToken)
      .then(function (s) {
        return fetchHubConfig(s).then(function (cfg) {
          sendResponse({ ok: true, config: cfg, settings: s });
        }).catch(function () {
          // Token may be stale if server reset its data_dir; re-handshake once
          return saveSettings({ extensionToken: "" })
            .then(ensureToken)
            .then(function (fresh) {
              return fetchHubConfig(fresh).then(function (cfg) {
                sendResponse({ ok: true, config: cfg, settings: fresh });
              });
            });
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

  if (msg.type === "EXT_ENRICH_ITEM") {
    enrichItemViaShopeeTab(msg.item).then(function (enriched) {
      sendResponse({ ok: true, item: enriched });
    });
    return true;
  }

  if (msg.type === "EXT_INGEST_ITEMS" || msg.type === "EXT_QUICK_SEND_SINGLE" || msg.type === "EXT_QUICK_SEND_BATCH") {
    getSettings()
      .then(ensureToken)
      .then(function (s) {
        var items = msg.items ? msg.items : (msg.item ? [msg.item] : []);
        var mode = msg.mode || s.defaultMode || "create_job";
        var deepEnrich = msg.deepEnrich !== false;
        var chain = deepEnrich
          ? Promise.all(items.map(enrichItemViaShopeeTab))
          : Promise.resolve(items);

        return chain.then(function (preparedItems) {
          var first = preparedItems[0] || {};
          var payload = {
            mode: mode,
            niche_id: msg.niche_id || first.niche_id || "kitchen_gadgets",
            template_id: msg.template_id || first.template_id || null,
            sub_id: msg.sub_id != null ? msg.sub_id : (s.subId || null),
            auto_download_media: s.autoDownloadMedia !== false,
            enqueue_ai_tasks: true,
            also_push_telegram: msg.also_push_telegram !== false,
            force_new_job: !!msg.force_new_job,
            items: preparedItems
          };
          return postIngestToHub(payload, s).catch(function (err) {
            if (String(err.message || "").indexOf("401") !== -1 || String(err.message || "").indexOf("Token") !== -1) {
              return saveSettings({ extensionToken: "" })
                .then(ensureToken)
                .then(function (fresh) {
                  return postIngestToHub(payload, fresh);
                });
            }
            throw err;
          });
        }).then(function (result) {
          sendResponse(Object.assign({ ok: true, hub_url: s.hubUrl || DEFAULT_SETTINGS.hubUrl }, result));
        });
      })
      .catch(function (err) {
        sendResponse({ ok: false, error: err.message });
      });
    return true;
  }
});
