const scopeLabel = document.getElementById("scopeLabel");
const allDomainsToggle = document.getElementById("allDomainsToggle");
const searchInput = document.getElementById("searchInput");
const refreshBtn = document.getElementById("refreshBtn");
const exportJsonBtn = document.getElementById("exportJsonBtn");
const exportNetscapeBtn = document.getElementById("exportNetscapeBtn");
const openImportBtn = document.getElementById("openImportBtn");
const clearBtn = document.getElementById("clearBtn");
const statusBanner = document.getElementById("statusBanner");
const importPanel = document.getElementById("importPanel");
const closeImportBtn = document.getElementById("closeImportBtn");
const importFileInput = document.getElementById("importFileInput");
const importTextarea = document.getElementById("importTextarea");
const runImportBtn = document.getElementById("runImportBtn");
const statsBar = document.getElementById("statsBar");
const cookieList = document.getElementById("cookieList");

let currentTabUrl = "";
let currentDomain = "";
let cachedCookies = [];

function showStatus(message, isError = false) {
  statusBanner.textContent = message;
  statusBanner.classList.remove("hidden", "error");
  if (isError) statusBanner.classList.add("error");
}

function cookieUrl(c) {
  const host = (c.domain || "").replace(/^\./, "");
  const proto = c.secure ? "https://" : "http://";
  return `${proto}${host}${c.path || "/"}`;
}

async function getActiveTab() {
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  return tabs[0] || null;
}

async function loadCookies() {
  const tab = await getActiveTab();
  currentTabUrl = tab?.url || "";
  try {
    currentDomain = currentTabUrl.startsWith("http") ? new URL(currentTabUrl).hostname : "";
  } catch {
    currentDomain = "";
  }

  const allDomains = allDomainsToggle.checked || !currentDomain;
  scopeLabel.textContent = allDomains ? "Scope: All domains" : `Domain: ${currentDomain}`;

  if (allDomains) {
    cachedCookies = await chrome.cookies.getAll({});
  } else {
    cachedCookies = await chrome.cookies.getAll({ url: currentTabUrl });
  }
  renderCookies();
}

function renderCookies() {
  const query = searchInput.value.trim().toLowerCase();
  const filtered = cachedCookies.filter((c) => {
    if (!query) return true;
    return (
      c.name.toLowerCase().includes(query) ||
      c.domain.toLowerCase().includes(query)
    );
  });

  if (filtered.length > 250) {
    statsBar.textContent = `Showing first 250 of ${filtered.length} cookie(s) (use search to filter)`;
  } else {
    statsBar.textContent = `${filtered.length} cookie(s)`;
  }
  cookieList.innerHTML = "";

  for (const c of filtered.slice(0, 250)) {
    const li = document.createElement("li");
    li.className = "cookie-item";

    const meta = document.createElement("div");
    meta.className = "cookie-meta";

    const name = document.createElement("div");
    name.className = "cookie-name";
    name.textContent = c.name;

    const dom = document.createElement("div");
    dom.className = "cookie-domain";
    const flags = [c.secure ? "Secure" : "", c.httpOnly ? "HttpOnly" : "", c.session ? "Session" : ""]
      .filter(Boolean)
      .join(" · ");
    dom.textContent = `${c.domain}${c.path}${flags ? " · " + flags : ""}`;

    const val = document.createElement("div");
    val.className = "cookie-val";
    val.textContent = c.value;

    meta.append(name, dom, val);

    const delBtn = document.createElement("button");
    delBtn.className = "del-btn";
    delBtn.textContent = "Del";
    delBtn.addEventListener("click", async () => {
      await chrome.cookies.remove({
        url: cookieUrl(c),
        name: c.name,
        storeId: c.storeId,
      });
      await loadCookies();
    });

    li.append(meta, delBtn);
    cookieList.appendChild(li);
  }
}

function downloadText(filename, content, mime = "text/plain") {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function toNetscape(cookies) {
  const lines = ["# Netscape HTTP Cookie File", "# Exported by CloakBrowser Cookies Manager"];
  for (const c of cookies) {
    const includeSub = c.domain.startsWith(".") ? "TRUE" : "FALSE";
    const secure = c.secure ? "TRUE" : "FALSE";
    const exp = c.expirationDate ? Math.floor(c.expirationDate) : 0;
    lines.push([c.domain, includeSub, c.path || "/", secure, exp, c.name, c.value].join("\t"));
  }
  return lines.join("\n") + "\n";
}

function parseCookiesInput(raw) {
  const trimmed = raw.trim();
  if (!trimmed) return [];
  if (trimmed.startsWith("[") || trimmed.startsWith("{")) {
    const parsed = JSON.parse(trimmed);
    const arr = Array.isArray(parsed) ? parsed : parsed.cookies || [];
    return arr;
  }
  const cookies = [];
  for (const line of trimmed.split(/\r?\n/)) {
    const s = line.trim();
    if (!s || (s.startsWith("#") && !s.startsWith("#HttpOnly_"))) continue;
    const httpOnly = s.startsWith("#HttpOnly_");
    const clean = httpOnly ? s.slice("#HttpOnly_".length) : s;
    const parts = clean.split("\t");
    if (parts.length < 7) continue;
    const [domain, _sub, path, secureStr, expStr, name, ...rest] = parts;
    const exp = Number(expStr);
    cookies.push({
      domain,
      path: path || "/",
      secure: secureStr.toUpperCase() === "TRUE",
      httpOnly,
      expirationDate: exp > 0 ? exp : undefined,
      name,
      value: rest.join("\t"),
    });
  }
  return cookies;
}

function mapSameSite(val) {
  if (!val) return "lax";
  const v = String(val).toLowerCase();
  if (v === "no_restriction" || v === "none") return "no_restriction";
  if (v === "strict") return "strict";
  if (v === "lax") return "lax";
  return "unspecified";
}

exportJsonBtn.addEventListener("click", async () => {
  const json = JSON.stringify(cachedCookies, null, 2);
  try {
    await navigator.clipboard.writeText(json);
  } catch {
    // clipboard may fail in some contexts
  }
  const tag = currentDomain || "all-cookies";
  downloadText(`${tag}-cookies.json`, json, "application/json");
  showStatus(`Exported ${cachedCookies.length} cookie(s) to JSON & copied to clipboard.`);
});

exportNetscapeBtn.addEventListener("click", async () => {
  const txt = toNetscape(cachedCookies);
  try {
    await navigator.clipboard.writeText(txt);
  } catch {
    // ignore
  }
  const tag = currentDomain || "all-cookies";
  downloadText(`${tag}-cookies.txt`, txt, "text/plain");
  showStatus(`Exported ${cachedCookies.length} cookie(s) to Netscape format.`);
});

openImportBtn.addEventListener("click", () => {
  importPanel.classList.toggle("hidden");
});

closeImportBtn.addEventListener("click", () => {
  importPanel.classList.add("hidden");
});

importFileInput.addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  if (!file) return;
  importTextarea.value = await file.text();
});

runImportBtn.addEventListener("click", async () => {
  let items = [];
  try {
    items = parseCookiesInput(importTextarea.value);
  } catch (err) {
    showStatus(`Invalid format: ${err.message}`, true);
    return;
  }
  if (!items.length) {
    showStatus("No valid cookies found in input.", true);
    return;
  }

  let ok = 0;
  let failed = 0;
  for (const c of items) {
    try {
      const domain = c.domain || currentDomain;
      if (!domain || !c.name) {
        failed++;
        continue;
      }
      const details = {
        url: cookieUrl({ ...c, domain }),
        name: c.name,
        value: c.value ?? "",
        path: c.path || "/",
        secure: Boolean(c.secure),
        httpOnly: Boolean(c.httpOnly),
        sameSite: mapSameSite(c.sameSite),
      };
      if (domain.startsWith(".")) {
        details.domain = domain;
      }
      const exp = c.expirationDate ?? c.expires;
      if (typeof exp === "number" && exp > 0) {
        details.expirationDate = exp;
      }
      await chrome.cookies.set(details);
      ok++;
    } catch {
      failed++;
    }
  }
  importPanel.classList.add("hidden");
  await loadCookies();
  showStatus(`Imported ${ok} cookie(s)${failed ? `, ${failed} failed` : ""}.`, failed > 0 && ok === 0);
});

clearBtn.addEventListener("click", async () => {
  if (!cachedCookies.length) {
    showStatus("No cookies to clear.");
    return;
  }
  if (!confirm(`Clear ${cachedCookies.length} listed cookie(s)?`)) {
    return;
  }
  for (const c of cachedCookies) {
    await chrome.cookies.remove({
      url: cookieUrl(c),
      name: c.name,
      storeId: c.storeId,
    });
  }
  await loadCookies();
  showStatus("Cleared listed cookies.");
});

allDomainsToggle.addEventListener("change", loadCookies);
searchInput.addEventListener("input", renderCookies);
refreshBtn.addEventListener("click", loadCookies);

loadCookies();
