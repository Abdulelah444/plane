/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/**
 * One sandbox contract for every piece of HTML Plane shows.
 *
 * The editor's HTML block, the copilot chat preview and the vault preview all
 * render untrusted HTML in an iframe. This module is the single place that
 * describes how: the sandbox tokens, the shell (charset, base and the injected
 * script), and the messages the frame and its host exchange.
 *
 * The frame is an opaque origin. That is the entire guarantee.
 */

/**
 * The sandbox the document runs in.
 *
 * `allow-scripts` lets inline and CDN scripts run; `allow-forms` and
 * `allow-popups` keep ordinary documents usable.
 *
 * Never add `allow-same-origin`. Combined with `allow-scripts` it would hand the
 * document the app's real origin: it could read cookies, `localStorage`, the
 * parent's DOM and call the API as the signed-in user. The opaque origin — no
 * storage, no cookies, no same-origin `fetch`, no reach into the parent — is
 * the whole guarantee. If something needs the app's origin, run it in the app,
 * not in this frame.
 */
export const HTML_BLOCK_SANDBOX = "allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox";

/** Every host ↔ frame message carries this key, so unrelated traffic is ignored. */
export const HTML_BLOCK_MESSAGE_KEY = "__planeHtmlBlock";

export type THtmlBlockTheme = "light" | "dark";

/** Host → frame. */
export type THtmlBlockHostMessage = { [HTML_BLOCK_MESSAGE_KEY]: true; theme: THtmlBlockTheme; height?: number };

/** Frame → host. */
export type THtmlBlockFrameMessage = {
  [HTML_BLOCK_MESSAGE_KEY]: true;
  height?: number;
  error?: string;
};

/** The default palette, applied only where the document set nothing itself. */
export const HTML_BLOCK_THEME_COLORS: Record<THtmlBlockTheme, { backgroundColor: string; color: string }> = {
  light: { backgroundColor: "#ffffff", color: "#1f2329" },
  dark: { backgroundColor: "#181818", color: "#e4e4e7" },
};

/**
 * The app's current theme, read from the document itself.
 *
 * next-themes writes `data-theme` on `<html>`; when it is absent (or names
 * something else) the system preference decides. This is the one place that
 * knows the channel, so every themed visual — the sandboxed HTML frame and the
 * in-document Mermaid diagram — reads the same source.
 */
export const readAppTheme = (): THtmlBlockTheme => {
  if (typeof document === "undefined") return "light";
  const root = document.documentElement;
  const attribute = root.getAttribute("data-theme") ?? "";
  if (attribute.includes("dark")) return "dark";
  if (attribute.includes("light")) return "light";
  if (typeof window === "undefined") return "light";
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
};

/**
 * In-memory stand-ins for `localStorage` / `sessionStorage`.
 *
 * Inside a sandboxed frame both throw `SecurityError` on every access, so a
 * document that reads them on start dies before it binds a single handler. A
 * plain `window.localStorage = …` assignment silently fails here;
 * `Object.defineProperty` with a getter is what sticks.
 *
 * This mirrors `STORAGE_SHIM` in `apps/api/plane/utils/vault_preview.py`, which
 * serves the vault preview. That copy lives in Python and ships separately, so
 * the literal is duplicated rather than shared — keep the two in step. Values
 * live for the life of the frame only.
 */
export const HTML_BLOCK_STORAGE_SHIM = `(function () {
  function memoryStorage() {
    var items = {};
    return {
      getItem: function (k) {
        k = String(k);
        return Object.prototype.hasOwnProperty.call(items, k) ? items[k] : null;
      },
      setItem: function (k, v) { items[String(k)] = String(v); },
      removeItem: function (k) { delete items[String(k)]; },
      clear: function () { items = {}; },
      key: function (i) {
        var keys = Object.keys(items);
        return i >= 0 && i < keys.length ? keys[i] : null;
      },
      get length() { return Object.keys(items).length; }
    };
  }
  function install(name) {
    var store = memoryStorage();
    try {
      Object.defineProperty(window, name, {
        configurable: true,
        enumerable: true,
        get: function () { return store; }
      });
    } catch (e) { /* a frozen global: leave the browser's own behaviour */ }
  }
  install("localStorage");
  install("sessionStorage");
})();`;

const THEMES_JSON = JSON.stringify(HTML_BLOCK_THEME_COLORS);

/**
 * The script injected into every frame, ahead of the document's own scripts.
 *
 * - Storage shim, so a document that persists a tab survives.
 * - Height reporting, so the block grows to fit.
 * - Error reporting, so a broken document shows a strip instead of a blank box.
 * - Theme, applied only where the document left it unset, so its design wins.
 *
 * The initial theme arrives on `<html data-plane-theme>`, written by the host
 * before the frame loads; later changes arrive as messages.
 */
export const HTML_BLOCK_SHELL_SCRIPT = `(function () {
${HTML_BLOCK_STORAGE_SHIM}
  var THEMES = ${THEMES_JSON};
  var painted = null;

  function post(payload) {
    try { parent.postMessage(payload, "*"); } catch (e) {}
  }

  /* ---- height ---- */
  function send() {
    try {
      var h = Math.max(
        document.documentElement ? document.documentElement.scrollHeight : 0,
        document.body ? document.body.scrollHeight : 0
      );
      post({ ${HTML_BLOCK_MESSAGE_KEY}: true, height: h });
    } catch (e) {}
  }

  /* ---- errors ---- */
  function describe(value) {
    try {
      if (!value) return "";
      if (typeof value === "string") return value;
      if (value.message) return String(value.message);
      return String(value);
    } catch (e) { return ""; }
  }
  function fail(value) {
    var text = describe(value);
    post({ ${HTML_BLOCK_MESSAGE_KEY}: true, error: text || "The visual threw an error" });
  }
  window.onerror = function (message) { fail(message); };
  window.addEventListener("unhandledrejection", function (event) {
    fail(event ? event.reason : "");
  });

  /* ---- theme ---- */
  /* True when the element paints something of its own: an inline colour, or a
     computed one that is not transparent. An author's own colour is a design
     choice, not something the app may overwrite. */
  function paints(el, property) {
    var inline = el.style[property];
    if (inline && inline !== "transparent" && inline !== "rgba(0, 0, 0, 0)") return true;
    var view = document.defaultView;
    if (!view || typeof view.getComputedStyle !== "function") return false;
    try {
      // getPropertyValue wants the CSS name, not the camelCase JS one.
      var computed = view.getComputedStyle(el).getPropertyValue(
        property === "backgroundColor" ? "background-color" : property
      );
      return Boolean(computed) && computed !== "transparent" && computed !== "rgba(0, 0, 0, 0)";
    } catch (e) { return false; }
  }

  /* Colours the document set: its own design, kept untouched for the life of
     the frame however the theme changes. "Set" means an inline colour, or a
     computed one that is not transparent — a rule in a stylesheet counts just
     as much as an inline style attribute. */
  var ownColors = {};
  var snapshotted = false;
  /* Inline values the shell itself wrote, keyed by element, so a repaint can
     tell its own work from the document's. */
  var shellPainted = [];
  function shellWrote(el, property) {
    var index = el === document.body ? 1 : 0;
    return shellPainted[index] && shellPainted[index][property];
  }
  function markShellPaint(el, property, value) {
    var index = el === document.body ? 1 : 0;
    shellPainted[index] = shellPainted[index] || {};
    shellPainted[index][property] = value;
  }

  /* Snapshot as late as possible — on load, once the body exists — so the
     body's own colours are seen too. A computed value can inherit from a parent
     the shell already painted, so every target is read before any is painted. */
  function snapshot() {
    if (snapshotted) return;
    var elements = [document.documentElement, document.body];
    var found = {};
    for (var i = 0; i < elements.length; i++) {
      var el = elements[i];
      if (!el) continue;
      ["backgroundColor", "color"].forEach(function (property) {
        var inline = el.style[property];
        if (inline && inline !== shellWrote(el, property)) {
          found[property] = true;
        } else if (!inline && !shellWrote(el, property) && paints(el, property)) {
          found[property] = true;
        }
      });
    }
    for (var key in found) ownColors[key] = true;
    snapshotted = true;
  }

  var currentTheme = null;

  /* Paint the shell's defaults: only where the document set nothing of its own,
     and repaint only what the shell wrote last time. */
  function applyTheme(name) {
    var palette = THEMES[name] || THEMES.light;
    var root = document.documentElement;
    if (!root) return;
    currentTheme = name;
    snapshot();
    try { root.style.colorScheme = name; } catch (e) {}
    var targets = [root, document.body];
    for (var i = 0; i < targets.length; i++) {
      var el = targets[i];
      if (!el) continue;
      ["backgroundColor", "color"].forEach(function (property) {
        if (ownColors[property]) return;
        var mine = shellWrote(el, property);
        var current = el.style[property];
        if (current && current !== mine) return;
        if (!mine && paints(el, property)) return;
        el.style[property] = palette[property];
        // Remember what the DOM normalised it to ("#fff" → "rgb(255, 255, 255)"),
        // so the next repaint recognises its own work.
        markShellPaint(el, property, el.style[property]);
      });
    }
  }

  window.addEventListener("message", function (event) {
    var data = event ? event.data : null;
    if (!data || data.${HTML_BLOCK_MESSAGE_KEY} !== true) return;
    if (data.theme === "dark" || data.theme === "light") applyTheme(data.theme);
    if (typeof data.height === "number" && data.height > 0) {
      /* The host lifted its cap: give the frame the height it asked for. */
      try { document.documentElement.style.minHeight = data.height + "px"; send(); } catch (e) {}
    }
  });

  /* ---- boot ---- */
  function requestedTheme() {
    try {
      var requested = document.documentElement.getAttribute("data-plane-theme");
      if (requested === "dark" || requested === "light") return requested;
    } catch (e) {}
    return null;
  }
  /* Early pass: right theme on first paint, before the body exists. */
  var initial = requestedTheme();
  if (initial) applyTheme(initial);
  /* Once the body is parsed, re-read the document's own colours (the early pass
     only saw <html>) and paint again. */
  window.addEventListener("load", function () {
    snapshotted = false;
    ownColors = {};
    try { document.documentElement.removeAttribute("data-plane-theme"); } catch (e) {}
    applyTheme(currentTheme || initial || "light");
    send();
  });
  window.addEventListener("resize", send);
  if (window.ResizeObserver) {
    try { new ResizeObserver(send).observe(document.documentElement); } catch (e) {}
  }
  send();
  setTimeout(send, 150);
})();`;

/**
 * The prefix a Vault reference carries. Mirrors `REF_PREFIX` in
 * `apps/api/plane/utils/copilot/document_storage.py`: the two sides must agree on
 * it, because a block written by one is opened by the other.
 */
export const VAULT_REF_PREFIX = "vault:";

/**
 * The file id inside a Vault reference (`vault:<file id>`), or `null`.
 *
 * A document that is too large to store in its block lives in the project Vault
 * and the block carries this reference instead of its source (see
 * `documentStorage` on the server). Anything that is not exactly one id is not a
 * reference: a stray string must never become a URL.
 */
export const vaultFileIdFromRef = (ref: unknown): string | null => {
  if (typeof ref !== "string") return null;
  const text = ref.trim();
  if (!text.startsWith(VAULT_REF_PREFIX)) return null;
  const fileId = text.slice(VAULT_REF_PREFIX.length).trim();
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(fileId) ? fileId : null;
};

const HEAD_OPEN_RE = /<head\b[^>]*>/i;
const DOCTYPE_RE = /^\s*<!doctype[^>]*>/i;
const HTML_TAG_RE = /^\s*(<html\b)([^>]*)(>)/i;
const HTML_OPEN_RE = /^\s*<html\b[^>]*>/i;
const CHARSET_RE = /<meta[^>]+charset=/i;
const BASE_RE = /<base\b/i;
const THEME_ATTR_RE = /\sdata-plane-theme\s*=\s*"[^"]*"/i;

/**
 * Mark the document's `<html>` with the theme before it loads, so the first
 * paint is already right. A document without an `<html>` tag gets a minimal
 * wrapper so the attribute has somewhere to live.
 */
export const withInitialTheme = (html: string, theme: THtmlBlockTheme): string => {
  const attr = ` data-plane-theme="${theme}"`;
  const htmlTag = HTML_TAG_RE.exec(html);
  if (htmlTag) {
    const opening = `${htmlTag[1]}${htmlTag[2].replace(THEME_ATTR_RE, "")}${attr}${htmlTag[3]}`;
    return `${html.slice(0, htmlTag.index)}${opening}${html.slice(htmlTag.index + htmlTag[0].length)}`;
  }
  const doctype = DOCTYPE_RE.exec(html);
  if (doctype) {
    return `${doctype[0]}<html${attr}>${html.slice(doctype[0].length)}</html>`;
  }
  return `<html${attr}>${html}</html>`;
};

/** Insert the charset/base the document needs without breaking its doctype. */
export const withShellMeta = (html: string): string => {
  const hasBase = BASE_RE.test(html);
  const hasCharset = CHARSET_RE.test(html);
  if (hasBase && hasCharset) return html;

  // The doctype must stay first, and the charset/base belong after it and any
  // `<html>` tag — ahead of the fragment, they would open a second `<html>`.
  let at = 0;
  const doctype = DOCTYPE_RE.exec(html);
  if (doctype && doctype.index === 0) at = doctype[0].length;
  const htmlTag = HTML_OPEN_RE.exec(html.slice(at));
  if (htmlTag) at += htmlTag[0].length;
  const injections = `${hasCharset ? "" : '<meta charset="utf-8" />'}${hasBase ? "" : '<base target="_blank" />'}`;
  return `${html.slice(0, at)}${injections}${html.slice(at)}`;
};

/**
 * Insert the shell script as early as possible: right after `<head>`, else right
 * after the doctype and `<html>` tag, else at the very top. The storage shim has
 * to be installed before the document's own first script runs.
 *
 * This runs before the theme wrapper, so a bare fragment keeps a single
 * `<html>` wrapper and one `<head>`-less document rather than a nested one.
 */
const injectShellScript = (html: string): string => {
  const script = `<script>${HTML_BLOCK_SHELL_SCRIPT}</script>`;
  const head = HEAD_OPEN_RE.exec(html);
  if (head) {
    const end = head.index + head[0].length;
    return `${html.slice(0, end)}${script}${html.slice(end)}`;
  }
  let at = 0;
  const doctype = DOCTYPE_RE.exec(html);
  if (doctype) at = doctype[0].length;
  const htmlTag = HTML_OPEN_RE.exec(html.slice(at));
  if (htmlTag) at += htmlTag[0].length;
  return `${html.slice(0, at)}${script}${html.slice(at)}`;
};

/**
 * The HTML the frame loads: the document plus a charset, a base target and one
 * shell script, tagged with the starting theme.
 */
export const buildSrcDoc = (html: string, theme: THtmlBlockTheme = "light"): string =>
  withInitialTheme(injectShellScript(withShellMeta(html || "")), theme);
