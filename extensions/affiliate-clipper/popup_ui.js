"use strict";

// Phần hiển thị dùng chung cho cửa sổ popup. Dữ liệu từ trang web luôn đi qua textContent, không ghép thành HTML.
(function () {
  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = String(text);
    return node;
  }

  function icon(name) {
    var node = el("span", "i i-" + name);
    node.setAttribute("aria-hidden", "true");
    return node;
  }

  function iconButton(name, label, onClick, extraClass) {
    var btn = el("button", "icon-btn" + (extraClass ? " " + extraClass : ""));
    btn.type = "button";
    btn.title = label;
    btn.setAttribute("aria-label", label);
    btn.appendChild(icon(name));
    btn.addEventListener("click", onClick);
    return btn;
  }

  function safeUrl(rawUrl) {
    try {
      var u = new URL(String(rawUrl || ""));
      if (u.protocol === "https:" || u.protocol === "http:") return u.toString();
    } catch (_e) {}
    return "";
  }

  var STATUS_ICONS = { ok: "circle-check", err: "triangle-alert", busy: "loader-circle", info: "info" };
  var hideTimer = null;

  function hideStatus() {
    clearTimeout(hideTimer);
    document.getElementById("status-box").hidden = true;
  }

  // kind: ok | err | busy | info. extra: { links: [{label, href}], action: {label, run} }
  function showStatus(text, kind, extra) {
    var box = document.getElementById("status-box");
    var opts = extra || {};
    clearTimeout(hideTimer);
    box.textContent = "";
    box.dataset.kind = kind || "info";
    box.appendChild(icon(STATUS_ICONS[kind] || "info"));

    var msg = el("div", "msg", String(text || "") + " ");
    (opts.links || []).forEach(function (l) {
      var href = safeUrl(l.href);
      if (!href) return;
      var a = el("a", "", l.label);
      a.href = href;
      a.target = "_blank";
      a.rel = "noopener";
      msg.appendChild(a);
    });
    if (opts.action) {
      var act = el("button", "text-btn", opts.action.label);
      act.type = "button";
      act.addEventListener("click", function () {
        hideStatus();
        opts.action.run();
      });
      msg.appendChild(act);
    }
    box.appendChild(msg);
    if (kind !== "busy") box.appendChild(iconButton("x", "Đóng thông báo", hideStatus));
    box.hidden = false;
    if (kind === "ok" && !(opts.links && opts.links.length)) hideTimer = setTimeout(hideStatus, 8000);
  }

  function setBusy(btn, busy) {
    btn.disabled = !!busy;
    btn.setAttribute("aria-busy", busy ? "true" : "false");
  }

  function setCount(node, n) {
    node.textContent = String(n);
    if (n) node.removeAttribute("data-zero");
    else node.setAttribute("data-zero", "");
  }

  function toggleSettings(open) {
    var panel = document.getElementById("settings-panel");
    var btn = document.getElementById("toggle-settings");
    var next = open === undefined ? panel.hidden : !!open;
    panel.hidden = !next;
    document.getElementById("main-view").hidden = next;
    btn.setAttribute("aria-expanded", next ? "true" : "false");
    btn.setAttribute("aria-label", next ? "Đóng cài đặt" : "Mở cài đặt");
    if (next) {
      var first = panel.querySelector("input");
      if (first) first.focus();
    }
  }

  // steps: danh sách việc cần làm theo thứ tự, thay cho đoạn chữ khi người dùng mới bắt đầu.
  function emptyState(iconName, title, text, links, steps) {
    var box = el("div", "empty");
    box.appendChild(icon(iconName));
    box.appendChild(el("strong", "", title));
    if (text) box.appendChild(el("span", "", text));
    if (steps && steps.length) {
      var list = el("ol", "steps");
      steps.forEach(function (s) { list.appendChild(el("li", "", s)); });
      box.appendChild(list);
    }
    if (links && links.length) {
      var row = el("div", "links");
      links.forEach(function (l) {
        if (l.run) {
          var b = el("button", "btn", l.label);
          b.type = "button";
          b.addEventListener("click", l.run);
          row.appendChild(b);
          return;
        }
        var a = el("a", "", l.label);
        a.href = l.href;
        a.target = "_blank";
        a.rel = "noopener";
        row.appendChild(a);
      });
      box.appendChild(row);
    }
    return box;
  }

  function thumb(rawUrl) {
    var url = safeUrl(rawUrl);
    var blank = el("span", "thumb");
    blank.appendChild(icon("image"));
    if (!url) return blank;
    var img = el("img", "thumb");
    img.alt = "";
    img.addEventListener("error", function () { img.replaceWith(blank); });
    img.src = url;
    return img;
  }

  // opts: { showMedia, linkPlaceholder, onLinkInput(idx, value), onRemove(idx) }
  function productRow(item, idx, opts) {
    var row = el("div", "prod-row");
    row.appendChild(thumb(item.image_urls && item.image_urls[0]));

    var meta = el("div", "prod-meta");
    var title = el("div", "prod-title", item.title || "Sản phẩm chưa có tên");
    title.title = String(item.title || "");
    meta.appendChild(title);

    var sub = el("div", "prod-sub");
    sub.appendChild(el("b", "", item.price != null ? Number(item.price).toLocaleString("vi-VN") + "đ" : "Chưa có giá"));
    if (item.commission_rate != null) {
      var pct = (item.commission_rate * 100).toFixed(1).replace(/\.0$/, "").replace(".", ",");
      sub.appendChild(el("span", "comm", "Hoa hồng " + pct + "%"));
    } else {
      sub.appendChild(el("span", "", "Chưa rõ hoa hồng"));
    }
    if (item.sales_volume != null) sub.appendChild(el("span", "", "Đã bán " + Number(item.sales_volume).toLocaleString("vi-VN")));
    if (opts.showMedia) {
      sub.appendChild(el("span", "", ((item.image_urls && item.image_urls.length) || 0) + " ảnh, " +
        ((item.video_urls && item.video_urls.length) || 0) + " video"));
    }
    meta.appendChild(sub);

    var field = el("div", "link-field");
    field.appendChild(icon("link"));
    var inp = el("input", "shortlink-input");
    inp.type = "text";
    inp.placeholder = opts.linkPlaceholder;
    inp.setAttribute("aria-label", "Link rút gọn của " + (item.title || "sản phẩm"));
    inp.value = String(item.short_link || "");
    field.classList.toggle("filled", !!inp.value);
    inp.addEventListener("input", function () {
      var v = inp.value.trim();
      field.classList.toggle("filled", !!v);
      opts.onLinkInput(idx, v);
    });
    field.appendChild(inp);
    meta.appendChild(field);
    row.appendChild(meta);
    row.appendChild(iconButton("x", "Bỏ khỏi giỏ", function () { opts.onRemove(idx); }, "danger"));
    return row;
  }

  window.ClipperUI = {
    el: el,
    icon: icon,
    iconButton: iconButton,
    safeUrl: safeUrl,
    showStatus: showStatus,
    hideStatus: hideStatus,
    setBusy: setBusy,
    setCount: setCount,
    toggleSettings: toggleSettings,
    emptyState: emptyState,
    productRow: productRow
  };
})();
