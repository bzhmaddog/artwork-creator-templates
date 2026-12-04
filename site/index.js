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
const BASE = location.protocol === "file:" ? PUBLISHED : new URL(".", location.href).href;
const INDEX = new URL("templates.json", BASE).href;
const DEFAULT_TITLE = document.title;
const ALL_VENDORS = "";

let templates = [];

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
    // The thumbnail on the left, the text on its right.
    el("a", { class: "card h-100 template-card flex-row align-items-center", href: "#" + encodeURIComponent(t.id) },
      latest ? el("div", { class: "card-thumb p-2" }, thumbnail(t, latest, fullName(t))) : null,
      el("div", { class: "card-body" },
        // Labeled fields: the vendor (when there is one) and the model; the template's name
        // too when it isn't the model's.
        el("dl", { class: "card-fields mb-1" },
          t.vendor ? el("dt", {}, "Vendor") : null,
          t.vendor ? el("dd", {}, t.vendor) : null,
          el("dt", {}, "Model"),
          el("dd", { class: "fw-semibold" }, t.model || t.name || t.id),
          t.model && t.name && t.name !== t.model ? el("dt", {}, "Template") : null,
          t.model && t.name && t.name !== t.model ? el("dd", {}, t.name) : null),
        t.description ? el("p", { class: "card-text small mb-1" }, t.description) : null,
        latest ? el("small", { class: "text-body-secondary" }, "v" + latest.version) : null)));
  node.dataset.vendor = t.vendor || "";
  node.dataset.search = [t.id, t.name, t.vendor, t.model, t.description].filter(Boolean).join(" ").toLowerCase();
  return node;
}

function versionItem(t, v, isLatest) {
  return el("div", { class: "version py-2" },
    el("div", { class: "d-flex flex-wrap align-items-center gap-2" },
      el("strong", {}, v.version),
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

function applyFilter() {
  const query = document.getElementById("filter").value.trim().toLowerCase();
  const vendor = document.getElementById("vendor").value;
  const cards = document.querySelectorAll("#templates .template");
  let shown = 0;
  for (const c of cards) {
    const match = (!query || c.dataset.search.includes(query)) && (vendor === ALL_VENDORS || c.dataset.vendor === vendor);
    c.classList.toggle("d-none", !match);
    if (match) shown++;
  }
  const noun = (n) => n + (n === 1 ? " template" : " templates");
  document.getElementById("count").textContent = shown === cards.length ? noun(cards.length) : shown + " of " + noun(cards.length);
}

function vendorSelect() {
  const select = document.getElementById("vendor");
  const vendors = [...new Set(templates.map((t) => t.vendor).filter(Boolean))].sort((a, b) => a.localeCompare(b));
  select.replaceChildren(el("option", { value: ALL_VENDORS }, "All vendors"), ...vendors.map((v) => el("option", { value: v }, v)));
  select.hidden = vendors.length < 2;
}

async function main() {
  document.getElementById("filter").addEventListener("input", applyFilter);
  document.getElementById("vendor").addEventListener("change", applyFilter);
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
    vendorSelect();
    applyFilter();
    window.addEventListener("hashchange", route);
    route();
  } catch (e) {
    status.className = "alert alert-danger";
    status.textContent = "Couldn't load " + INDEX + ": " + e.message;
  }
}

// A classic script can't use top-level await (see the top); main() reports its own errors.
void main();
