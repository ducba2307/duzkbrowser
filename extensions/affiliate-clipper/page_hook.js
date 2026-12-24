(function () {
  "use strict";

  var MSG_SOURCE = "AFFILIATE_CLIPPER_PAGE_HOOK";

  function postHook(kind, payload) {
    try {
      window.postMessage({ source: MSG_SOURCE, kind: kind, payload: payload }, "*");
    } catch (_) {
      // ignore
    }
  }

  function toImageUrl(val) {
    if (!val || typeof val !== "string") return "";
    var s = val.trim();
    if (!s) return "";
    if (/^https?:\/\//i.test(s)) return s;
    return "https://down-vn.img.susercontent.com/file/" + s;
  }

  function scanObjectForShortlinks(obj, bag, depth) {
    if (!obj || typeof obj !== "object" || depth > 7) return;
    if (Array.isArray(obj)) {
      for (var i = 0; i < obj.length; i++) {
        scanObjectForShortlinks(obj[i], bag, depth + 1);
      }
      return;
    }

    var shortUrl = obj.shortLink || obj.short_link || obj.offerLink || obj.offer_link || obj.landingPageLink;
    if (typeof shortUrl === "string" && /https?:\/\/s\.shopee\.vn\/[A-Za-z0-9_-]+/i.test(shortUrl)) {
      bag.push({
        short_link: shortUrl.trim(),
        item_id: String(obj.itemId || obj.item_id || obj.itemid || ""),
        shop_id: String(obj.shopId || obj.shop_id || obj.shopid || ""),
        product_name: obj.productName || obj.name || ""
      });
    }

    // Also inspect direct string fields containing s.shopee.vn
    var keys = Object.keys(obj);
    for (var k = 0; k < keys.length; k++) {
      var val = obj[keys[k]];
      if (typeof val === "string" && val.indexOf("s.shopee.vn/") !== -1) {
        var m = val.match(/https?:\/\/s\.shopee\.vn\/[A-Za-z0-9_-]+/i);
        if (m) {
          bag.push({
            short_link: m[0],
            item_id: String(obj.itemId || obj.item_id || obj.itemid || ""),
            shop_id: String(obj.shopId || obj.shop_id || obj.shopid || ""),
            product_name: obj.productName || obj.name || ""
          });
        }
      } else if (val && typeof val === "object") {
        scanObjectForShortlinks(val, bag, depth + 1);
      }
    }
  }

  function extractOfferItems(obj, out, depth) {
    if (!obj || typeof obj !== "object" || depth > 7) return;
    if (Array.isArray(obj)) {
      for (var i = 0; i < obj.length; i++) {
        extractOfferItems(obj[i], out, depth + 1);
      }
      return;
    }
    if ((obj.itemId || obj.item_id || obj.itemid) && (obj.productName || obj.name || obj.title)) {
      var comm = obj.commissionRate != null ? obj.commissionRate : (obj.commission != null ? obj.commission : obj.default_commission_rate);
      var imgs = [];
      if (obj.imageUrl) imgs.push(toImageUrl(obj.imageUrl));
      if (obj.image) imgs.push(toImageUrl(obj.image));
      if (Array.isArray(obj.images)) {
        obj.images.forEach(function (im) {
          var u = toImageUrl(im);
          if (u && imgs.indexOf(u) === -1) imgs.push(u);
        });
      }
      imgs = imgs.filter(function (u) {
        return u && !/\.svg(\?|$)/i.test(u) && !/\/static\/img\/|label_|badge/i.test(u);
      });
      var rawPrice = obj.priceMin != null ? obj.priceMin : (obj.price_min != null ? obj.price_min : (obj.price != null ? obj.price : null));
      if (typeof rawPrice === "number" && rawPrice > 100000000) {
        rawPrice = Math.round(rawPrice / 100000);
      }
      out.push({
        external_id: String(obj.itemId || obj.item_id || obj.itemid),
        shop_id: String(obj.shopId || obj.shop_id || obj.shopid || ""),
        title: String(obj.productName || obj.name || obj.title).trim(),
        price: rawPrice,
        commission_rate: comm,
        sales_volume: obj.sales != null ? obj.sales : (obj.historical_sold != null ? obj.historical_sold : obj.sold),
        rating: obj.ratingStar != null ? obj.ratingStar : obj.rating,
        image_urls: imgs,
        product_url: obj.productLink || obj.product_link || "",
        affiliate_base_url: obj.offerLink || obj.shortLink || obj.short_link || obj.productLink || obj.product_link || "",
        short_link: (obj.offerLink || obj.shortLink || obj.short_link || "").indexOf("s.shopee.vn") !== -1
          ? (obj.offerLink || obj.shortLink || obj.short_link)
          : ""
      });
    }
    var keys = Object.keys(obj);
    for (var k = 0; k < keys.length; k++) {
      var v = obj[keys[k]];
      if (v && typeof v === "object") {
        extractOfferItems(v, out, depth + 1);
      }
    }
  }

  function extractPdpAndRatings(url, data) {
    if (!data || typeof data !== "object") return;
    var root = data.data || data;

    // 1. Shopee PDP get_pc / item/get
    if (url.indexOf("pdp/get") !== -1 || url.indexOf("item/get") !== -1 || (root.item && root.item.itemid)) {
      var item = root.item || root;
      if (item && (item.itemid || item.item_id) && item.title) {
        var images = [];
        var rawImgs = item.images || (root.product_images && root.product_images.images) || [];
        if (Array.isArray(rawImgs)) {
          for (var i = 0; i < rawImgs.length; i++) {
            var u = toImageUrl(rawImgs[i]);
            if (u && images.indexOf(u) === -1) images.push(u);
          }
        }
        var videos = [];
        var vlist = item.video_info_list || (root.product_images && root.product_images.video && [root.product_images.video]) || [];
        if (Array.isArray(vlist)) {
          for (var j = 0; j < vlist.length; j++) {
            var v = vlist[j] || {};
            var vurl = (v.default_format && v.default_format.url) || v.url || "";
            if (!vurl && Array.isArray(v.formats) && v.formats.length) {
              vurl = v.formats[0].url || "";
            }
            if (vurl && videos.indexOf(vurl) === -1) videos.push(vurl);
          }
        }
        var facts = [];
        var rawAttrs = item.attributes || (root.product_attributes && root.product_attributes.attrs) || [];
        if (Array.isArray(rawAttrs)) {
          for (var a = 0; a < Math.min(rawAttrs.length, 15); a++) {
            var attr = rawAttrs[a];
            if (attr && attr.name && attr.value && !/^(đang cập nhật|-|không có sẵn|không)$/i.test(String(attr.value).trim())) {
              if (!/(số lượng hàng khuyến mãi|số sản phẩm còn lại|tên tổ chức|địa chỉ tổ chức)/i.test(String(attr.name))) {
                facts.push(attr.name + ": " + attr.value);
              }
            }
          }
        }
        if (Array.isArray(item.models) && item.models.length) {
          var varNames = [];
          for (var m = 0; m < Math.min(item.models.length, 5); m++) {
            if (item.models[m] && item.models[m].name) varNames.push(String(item.models[m].name).trim());
          }
          if (varNames.length) facts.push("Phân loại: " + varNames.join(", "));
        }
        var rawDesc = item.description || (root.product_description && root.product_description.description) || (typeof root.product_description === "string" ? root.product_description : "");
        if (rawDesc && typeof rawDesc === "string") {
          facts.push(rawDesc.replace(/\s+/g, " ").trim().slice(0, 280));
        }

        var priceRaw = item.price_min != null ? item.price_min : item.price;
        if (priceRaw == null && root.product_price && root.product_price.price) {
          var pp = root.product_price.price;
          priceRaw = (pp.single_value && pp.single_value > 0) ? pp.single_value : (pp.range_min > 0 ? pp.range_min : null);
        }
        if (typeof priceRaw === "number" && priceRaw > 100000000) {
          priceRaw = Math.round(priceRaw / 100000);
        }
        var rStar = (item.item_rating && item.item_rating.rating_star) || (root.product_review && root.product_review.rating_star) || null;

        postHook("PDP_DETAIL", {
          external_id: String(item.itemid || item.item_id),
          shop_id: String(item.shopid || item.shop_id || ""),
          title: String(item.title).trim(),
          price: priceRaw,
          rating: rStar ? Number(Number(rStar).toFixed(2)) : null,
          sales_volume: item.historical_sold || item.sold || null,
          stock_status: (item.stock != null && Number(item.stock) <= 0) ? "out_of_stock" : "in_stock",
          image_urls: images,
          video_urls: videos,
          product_facts: facts
        });
      }
    }

    // 2. Shopee Buyer Ratings / Review Videos
    if (url.indexOf("get_ratings") !== -1 && root && Array.isArray(root.ratings)) {
      var revImgs = [];
      var revVids = [];
      var extId = "";
      for (var r = 0; r < root.ratings.length; r++) {
        var rt = root.ratings[r];
        if (!rt) continue;
        if (!extId && rt.itemid) extId = String(rt.itemid);
        if (Array.isArray(rt.images)) {
          for (var ri = 0; ri < rt.images.length; ri++) {
            var iu = toImageUrl(rt.images[ri]);
            if (iu && revImgs.indexOf(iu) === -1) revImgs.push(iu);
          }
        }
        if (Array.isArray(rt.videos)) {
          for (var rv = 0; rv < rt.videos.length; rv++) {
            var vobj = rt.videos[rv] || {};
            var rvu = vobj.url || (vobj.mms_data && vobj.mms_data.formats && vobj.mms_data.formats[0] && vobj.mms_data.formats[0].url) || "";
            if (rvu && revVids.indexOf(rvu) === -1) revVids.push(rvu);
          }
        }
      }
      if (revImgs.length || revVids.length) {
        postHook("PDP_REVIEWS", {
          external_id: extId,
          image_urls: revImgs.slice(0, 6),
          video_urls: revVids.slice(0, 4)
        });
      }
    }
  }

  function handleJsonPayload(url, data) {
    try {
      var shortlinks = [];
      scanObjectForShortlinks(data, shortlinks, 0);
      if (shortlinks.length) {
        postHook("SHORTLINKS", shortlinks);
      }
      if (url.indexOf("affiliate.shopee.vn") !== -1 || location.hostname === "affiliate.shopee.vn") {
        var offers = [];
        extractOfferItems(data, offers, 0);
        if (offers.length) {
          postHook("AFFILIATE_OFFERS", offers);
        }
      }
      extractPdpAndRatings(url, data);
    } catch (_) {
      // ignore parse edge cases
    }
  }

  // Wrap fetch
  if (typeof window.fetch === "function") {
    var origFetch = window.fetch;
    window.fetch = function () {
      var reqArg = arguments[0];
      var url = typeof reqArg === "string" ? reqArg : (reqArg && reqArg.url) || "";
      return origFetch.apply(this, arguments).then(function (resp) {
        try {
          var ct = resp.headers && resp.headers.get ? (resp.headers.get("content-type") || "") : "";
          if (ct.indexOf("json") !== -1 || url.indexOf("graphql") !== -1 || url.indexOf("shopee") !== -1) {
            resp.clone().json().then(function (json) {
              handleJsonPayload(url, json);
            }).catch(function () {});
          }
        } catch (_) {}
        return resp;
      });
    };
  }

  // Wrap XMLHttpRequest
  var OrigXHR = window.XMLHttpRequest;
  if (OrigXHR && OrigXHR.prototype) {
    var origOpen = OrigXHR.prototype.open;
    OrigXHR.prototype.open = function (_method, url) {
      this.__ac_url = String(url || "");
      return origOpen.apply(this, arguments);
    };
    var origSend = OrigXHR.prototype.send;
    OrigXHR.prototype.send = function () {
      var self = this;
      self.addEventListener("load", function () {
        try {
          if (self.responseType && self.responseType !== "" && self.responseType !== "text" && self.responseType !== "json") {
            return;
          }
          var url = self.__ac_url || "";
          if (url.indexOf("shopee") === -1 && url.indexOf("graphql") === -1) return;
          var parsed = self.responseType === "json" ? self.response : JSON.parse(self.responseText);
          handleJsonPayload(url, parsed);
        } catch (_) {}
      });
      return origSend.apply(self, arguments);
    };
  }
})();
