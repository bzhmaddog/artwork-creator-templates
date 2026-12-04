// The script of index.html: fetches templates.json and builds the page, a card per
// template, and a template's own page when the address ends with #<id>.
// A classic deferred script rather than a module, so the page also works opened from disk
// (browsers refuse module scripts from file:// URLs).
"use strict";

// Every value comes from templates.json, so the page only sets textContent and checked
// URLs: nothing from the index is ever parsed as HTML.

// The site the page lists: where it is served from (GitHub Pages, or make serve's preview),
// the published one when the page is opened from disk.
const PUBLISHED = "https://bzhmaddog.github.io/artwork-creator-templates/";
const FROM_DISK = location.protocol === "file:";
const BASE = FROM_DISK ? PUBLISHED : new URL(".", location.href).href;
// What the page fetches: fixed addresses, never built from the page's own address (which a
// link can choose): relative ones, which the browser resolves against the page, or the
// published site's when the page is opened from disk.
const SITE = FROM_DISK ? PUBLISHED : "";
const INDEX = SITE + "templates.json";
// The controllers database the Pages workflow publishes next to the index: its vendors and
// models are suggested, and a vendor is also found by another name it sold under (Haute42
// for Cosmox). The page works without it.
const CONTROLLERS = SITE + "controllers.json";
const DEFAULT_TITLE = document.title;

let templates = [];
// A vendor's names in lowercase (its name and aliases), by its name in lowercase.
let vendorNames = new Map();
// The controllers database's vendors, each {name, models: [model names]}, for the
// suggestions; empty until it loads (or when it can't).
let catalog = [];
// The database's vendor holding the models whose maker isn't known: never suggested as a
// vendor (as in the app).
const UNKNOWN_VENDOR = "independent";

function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (key === "class") node.className = value;
    else node.setAttribute(key, value);
  }
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : String(child));
  }
  return node;
}

// An http(s) URL resolved against the site, or null: anything else is never linked.
function safeUrl(url) {
  try {
    const parsed = new URL(url, BASE);
    if (parsed.protocol === "https:" || parsed.protocol === "http:") return parsed.href;
  } catch (e) {
    // Not a URL.
  }
  return null;
}

// Where the site serves a version's thumbnail (the Pages workflow copies it there from the
// release: template_index.py site-assets).
function thumbnailUrl(t, v) {
  return new URL("thumbnails/" + encodeURIComponent(t.id) + "-" + encodeURIComponent(v.version) + ".jpg", BASE).href;
}

function thumbnail(t, v, alt) {
  return el("img", { class: "thumb border", src: thumbnailUrl(t, v), alt, loading: "lazy" });
}

// The controller a template fits: its model, else its name (templates made before models).
function modelOf(t) {
  return t.model || t.name || t.id;
}

// Text as compared: trimmed, in lowercase.
function key(text) {
  return String(text || "").trim().toLowerCase();
}

// Unique values, in alphabetical order.
function sortedUnique(values) {
  return [...new Set(values.filter(Boolean))].sort((a, b) => a.localeCompare(b));
}

// "Cosmox - T16", or the name alone, as the app shows it.
function fullName(t) {
  return t.vendor ? t.vendor + " - " + t.name : t.name || t.id;
}

// Below zero when version a is before b.
function compareVersions(a, b) {
  const pa = String(a).split(".").map(Number);
  const pb = String(b).split(".").map(Number);
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    const d = (pa[i] || 0) - (pb[i] || 0);
    if (d) return d;
  }
  return 0;
}

// Versions newest first, whatever their order in the file.
function versionsOf(t) {
  return [...(t.versions || [])].sort((a, b) => compareVersions(b.version, a.version));
}

function latestOf(t) {
  const versions = versionsOf(t);
  return versions.find((v) => v.version === t.latest) || versions[0];
}

// How long ago a date (YYYY-MM-DD) was, in words; the date itself when it can't be read.
function ago(date) {
  const [y, m, d] = String(date).split("-").map(Number);
  const then = new Date(y, m - 1, d);
  if (Number.isNaN(then.getTime())) return date;
  const now = new Date();
  const days = Math.round((then - new Date(now.getFullYear(), now.getMonth(), now.getDate())) / 86400000);
  const words = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
  if (Math.abs(days) < 7) return words.format(days, "day");
  if (Math.abs(days) < 30) return words.format(Math.round(days / 7), "week");
  if (Math.abs(days) < 365) return words.format(Math.round(days / 30), "month");
  return words.format(Math.round(days / 365), "year");
}

function size(bytes) {
  return bytes >= 1048576 ? (bytes / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(bytes / 1024)) + " KB";
}

// A link to a version's zip, or nothing when its URL isn't http(s).
function downloadButton(v, text, classes) {
  const url = safeUrl(v.file?.url);
  if (!url) return null;
  return el("a", { class: classes, href: url, download: "" }, text, v.file.size ? " (" + size(v.file.size) + ")" : "");
}

function card(t) {
  const latest = latestOf(t);
  const node = el("div", { class: "col template" },
    el("a", { class: "card h-100 template-card", href: "#" + encodeURIComponent(t.id) },
      // Its name, then its latest version and whether that one is verified.
      el("div", { class: "card-title-line d-flex align-items-center gap-2 px-2 pt-2" },
        el("span", { class: "fw-semibold text-truncate" }, t.name || modelOf(t)),
        latest ? el("small", { class: "text-body-secondary flex-shrink-0" }, "v" + latest.version) : null,
        latest ? verifiedMark(latest) : null),
      // The thumbnail on the left, the text on its right.
      el("div", { class: "d-flex flex-row align-items-start" },
        latest ? el("div", { class: "card-thumb p-2" }, thumbnail(t, latest, fullName(t))) : null,
        // Level with the thumbnail's top.
        el("div", { class: "card-body py-2" },
          // Labeled fields: the vendor (when there is one) and the model.
          el("dl", { class: "card-fields mb-1" },
            t.vendor ? el("dt", {}, "Vendor") : null,
            t.vendor ? el("dd", {}, t.vendor) : null,
            el("dt", {}, "Model"),
            el("dd", { class: "fw-semibold" }, modelOf(t))),
          t.description ? el("p", { class: "card-text small mb-0" }, t.description) : null))));
  node.dataset.vendor = key(t.vendor);
  node.dataset.model = key(modelOf(t));
  node.dataset.search = [t.id, t.name, t.vendor, t.model, t.description].filter(Boolean).join(" ").toLowerCase();
  return node;
}

const SVG_NS = "http://www.w3.org/2000/svg";

// A blue rosette with a white check, before a version printed and checked on the
// controller ("verified": true), saying so in its tooltip; nothing for the others.
// Drawn here: a 16 × 16 SVG.
function verifiedMark(v) {
  if (v.verified !== true) return null;
  const svg = document.createElementNS(SVG_NS, "svg");
  const set = (node, attrs) => {
    for (const [k, value] of Object.entries(attrs)) node.setAttribute(k, value);
    return node;
  };
  const label = "Verified: printed and checked on the controller";
  set(svg, { viewBox: "0 0 16 16", width: "1em", height: "1em", class: "verified-mark text-primary flex-shrink-0", role: "img", "aria-label": label });
  // Twelve rounded bumps around the middle.
  const points = [];
  for (let i = 0; i < 24; i++) {
    const r = i % 2 ? 6.3 : 7.3;
    const a = (i * Math.PI) / 12;
    points.push((8 + r * Math.cos(a)).toFixed(2) + "," + (8 + r * Math.sin(a)).toFixed(2));
  }
  const rosette = set(document.createElementNS(SVG_NS, "polygon"), {
    points: points.join(" "), fill: "currentColor", stroke: "currentColor", "stroke-width": "1.2", "stroke-linejoin": "round",
  });
  const check = set(document.createElementNS(SVG_NS, "path"), {
    d: "M4.9 8.3l2.1 2.1 4.1-4.4", fill: "none", stroke: "#fff", "stroke-width": "1.7", "stroke-linecap": "round", "stroke-linejoin": "round",
  });
  svg.append(rosette, check);
  // The browser's tooltip, on the whole icon, as the page's other hints.
  return el("span", { class: "d-inline-flex", title: label }, svg);
}

function versionItem(t, v, isLatest) {
  return el("div", { class: "version py-2" },
    el("div", { class: "d-flex flex-wrap align-items-center gap-2" },
      el("strong", { class: "d-inline-flex align-items-center gap-1" }, verifiedMark(v), v.version),
      isLatest ? el("span", { class: "badge text-bg-success" }, "latest") : null,
      v.released ? el("small", { class: "text-body-secondary", title: v.released }, "published " + ago(v.released)) : null,
      isLatest ? null : downloadButton(v, "Download", "small ms-auto")),
    v.changes ? el("p", { class: "mb-0" }, v.changes) : null);
}

// A template's own page: its thumbnail large, how to install it, and its versions.
function showDetail(t) {
  const detail = document.getElementById("detail");
  const versions = versionsOf(t);
  const latest = latestOf(t);
  detail.replaceChildren(
    el("p", {}, el("a", { href: "#" }, "← All templates")),
    el("h2", { class: "mb-1" }, fullName(t)),
    t.description ? el("p", { class: "lead" }, t.description) : null,
    latest ? thumbnail(t, latest, fullName(t)) : null,
    el("div", { class: "my-3" },
      latest ? downloadButton(latest, "Download v" + latest.version, "btn btn-primary") : null),
    el("p", { class: "text-body-secondary" },
      "In Artwork Creator, open Tools > Templates > Import template... and pick the downloaded zip, or drop it on the window."),
    el("h3", { class: "h5 mt-4" }, "Versions"),
    ...versions.map((v) => versionItem(t, v, v === latest)));
  document.title = fullName(t) + " - " + DEFAULT_TITLE;
  document.getElementById("list").hidden = true;
  detail.hidden = false;
  window.scrollTo(0, 0);
}

function showList() {
  document.getElementById("detail").hidden = true;
  document.getElementById("list").hidden = false;
  document.title = document.getElementById("title").textContent;
}

// The template the address names (#<id>), else the list.
function route() {
  let id = "";
  try {
    id = decodeURIComponent(location.hash.slice(1));
  } catch {
    // A malformed address: show the list.
  }
  const t = id && templates.find((x) => x.id === id);
  if (t) showDetail(t);
  else showList();
}

// Whether a template's vendor (lowercase) is the one typed: its name, or another it sold
// under, starting with what is typed (so the list narrows while typing). Anything matches
// nothing typed.
function vendorMatches(vendor, typed) {
  if (!typed) return true;
  const names = vendorNames.get(vendor) || [vendor];
  return names.some((n) => n.startsWith(typed));
}

function modelMatches(model, typed) {
  return !typed || model.startsWith(typed);
}

// Shows the cards of the vendor and model typed whose text holds the search.
function applyFilter() {
  const query = key(document.getElementById("filter").value);
  const vendor = key(document.getElementById("vendor").value);
  const model = key(document.getElementById("model").value);
  const cards = document.querySelectorAll("#templates .template");
  let shown = 0;
  for (const c of cards) {
    const match = vendorMatches(c.dataset.vendor, vendor) && modelMatches(c.dataset.model, model)
      && (!query || c.dataset.search.includes(query));
    c.classList.toggle("d-none", !match);
    if (match) shown++;
  }
  // A vendor or model picked that has no template yet: said, rather than an empty page.
  document.getElementById("none").hidden = shown > 0 || cards.length === 0;
  const noun = (n) => n + (n === 1 ? " template" : " templates");
  document.getElementById("count").textContent = shown === cards.length ? noun(cards.length) : shown + " of " + noun(cards.length);
}

// The suggestions: every vendor of the controllers database and of the templates, and the
// models of the vendor typed (all of them while none is), templates or not. A template's
// name is never suggested as a model, even where it stands in for a missing one.
// The values each field suggests, set by fillSuggestions.
const suggestions = { vendor: [], model: [] };

function fillSuggestions() {
  const vendors = sortedUnique([...catalog.filter((v) => v.id !== UNKNOWN_VENDOR).map((v) => v.name), ...templates.map((t) => t.vendor)]);
  suggestions.vendor = vendors;
  const vendor = key(document.getElementById("vendor").value);
  const models = sortedUnique([
    ...catalog.filter((v) => vendorMatches(key(v.name), vendor)).flatMap((v) => v.models),
    // Their models, not the names standing in for one (templates made before models).
    ...templates.filter((t) => vendorMatches(key(t.vendor), vendor)).map((t) => t.model),
  ]);
  suggestions.model = models;
  return models;
}

// Makes the field `id` suggest the values `values()` gives that start with what is typed (all
// while it is empty), in Bootstrap's dropdown menu under it (the menu `id` + "s"), so the
// list follows the page's theme, unlike a <datalist>'s. Up and Down go through them, Enter
// or a click takes one, Esc closes the list; anything else can be typed. A value taken is
// put in the field and its input event sent, as if typed.
function suggest(id, values) {
  const input = document.getElementById(id);
  const menu = document.getElementById(id + "s");
  let items = [];
  let active = -1;

  function setActive(k) {
    items.forEach((item, i) => item.classList.toggle("active", i === k));
    active = k;
    if (k >= 0) {
      input.setAttribute("aria-activedescendant", items[k].id);
      items[k].scrollIntoView({ block: "nearest" });
    } else {
      input.removeAttribute("aria-activedescendant");
    }
  }

  function close() {
    menu.classList.remove("show");
    input.setAttribute("aria-expanded", "false");
    setActive(-1);
  }

  function take(value) {
    input.value = value;
    input.dispatchEvent(new Event("input"));
    close();
  }

  // The values starting with what is typed, the part typed in bold.
  function open() {
    const typed = key(input.value);
    const shown = values().filter((v) => key(v).startsWith(typed) && key(v) !== typed);
    items = shown.map((v, i) => {
      const item = el("button", { type: "button", class: "dropdown-item", role: "option", id: id + "-option-" + i, tabindex: "-1" },
        el("strong", {}, v.slice(0, typed.length)), v.slice(typed.length));
      // Pressed, the field keeps the focus (so the list doesn't close first).
      item.addEventListener("mousedown", (e) => e.preventDefault());
      item.addEventListener("click", () => take(v));
      return item;
    });
    menu.replaceChildren(...items.map((item) => el("li", { role: "presentation" }, item)));
    active = -1;
    input.removeAttribute("aria-activedescendant");
    menu.classList.toggle("show", items.length > 0);
    input.setAttribute("aria-expanded", String(items.length > 0));
  }

  input.addEventListener("focus", open);
  input.addEventListener("input", () => {
    if (document.activeElement === input) open();
  });
  input.addEventListener("blur", close);
  input.addEventListener("keydown", (e) => {
    const shown = menu.classList.contains("show");
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!shown) return open();
      const n = items.length;
      setActive(e.key === "ArrowDown" ? (active + 1) % n : active <= 0 ? n - 1 : active - 1);
    } else if (e.key === "Enter" && shown && active >= 0) {
      e.preventDefault();
      items[active].click();
    } else if (e.key === "Escape" && shown) {
      // Closes the list without clearing the field, as a search field's Esc would.
      e.preventDefault();
      close();
    } else if (e.key === "Tab") {
      close();
    }
  });
}

// Another vendor chosen: its models suggested, and a model typed that it doesn't make
// cleared.
function vendorChanged() {
  const models = fillSuggestions().map(key);
  const input = document.getElementById("model");
  if (key(input.value) && !models.some((m) => modelMatches(m, key(input.value)))) input.value = "";
  applyFilter();
}

// The vendors' other names and every model, from the controllers database; without it,
// vendors are found by their name alone and only those with templates are suggested.
async function loadVendorNames() {
  try {
    const response = await fetch(CONTROLLERS, { cache: "no-cache" });
    if (!response.ok) return;
    const db = await response.json();
    const names = new Map();
    const vendors = [];
    for (const v of Array.isArray(db?.vendors) ? db.vendors : []) {
      if (typeof v?.name !== "string") continue;
      const aliases = Array.isArray(v.aliases) ? v.aliases.filter((a) => typeof a === "string") : [];
      names.set(key(v.name), [v.name, ...aliases].map(key));
      const models = (Array.isArray(v.models) ? v.models : []).map((m) => m?.name).filter((m) => typeof m === "string");
      vendors.push({ id: v.id, name: v.name, models });
    }
    vendorNames = names;
    catalog = vendors;
    fillSuggestions();
    applyFilter();
  } catch {
    // No database: vendors by name only.
  }
}

async function main() {
  document.getElementById("filter").addEventListener("input", applyFilter);
  document.getElementById("vendor").addEventListener("input", vendorChanged);
  suggest("vendor", () => suggestions.vendor);
  suggest("model", () => suggestions.model);
  document.getElementById("model").addEventListener("input", applyFilter);
  document.getElementById("index-link").href = INDEX;
  const status = document.getElementById("status");
  try {
    const response = await fetch(INDEX, { cache: "no-cache" });
    if (!response.ok) throw new Error("HTTP " + response.status);
    const index = await response.json();
    if (!index || !Array.isArray(index.templates)) throw new Error("no templates list in the file");
    const title = index.name || DEFAULT_TITLE;
    document.getElementById("title").textContent = title;
    document.title = title;
    // By vendor, those without one first, then by name, as the app lists them.
    templates = [...index.templates].sort((a, b) =>
      String(a.vendor || "").localeCompare(String(b.vendor || "")) || String(a.name || a.id).localeCompare(String(b.name || b.id)));
    document.getElementById("templates").append(...templates.map(card));
    status.hidden = true;
    if (!templates.length) {
      status.textContent = "No template released yet.";
      status.hidden = false;
    }
    fillSuggestions();
    applyFilter();
    void loadVendorNames();
    window.addEventListener("hashchange", route);
    route();
  } catch (e) {
    status.className = "alert alert-danger";
    status.textContent = "Couldn't load " + new URL(INDEX, BASE).href + ": " + e.message;
  }
}

// A classic script can't use top-level await (see the top); main() reports its own errors.
void main();
