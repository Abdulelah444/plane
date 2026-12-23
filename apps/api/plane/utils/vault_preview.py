# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Prepare a vault HTML file for the sandboxed preview.

A preview iframe runs with an opaque origin (``allow-scripts`` but never
``allow-same-origin``), so ``localStorage``, ``sessionStorage``, ``document.cookie``
and ``caches`` all *throw* ``SecurityError`` on access. A document that reads any
of them on start dies before it binds a single handler, which is exactly how a
single-file app that persists a tab breaks in the preview.

:func:`prepare_html_document` injects an in-memory stand-in for the two Web
Storage APIs ahead of the document's own first script, so those documents keep
working (the stored values simply live for the life of the preview). Nothing
else is touched: no ``<base>`` is added, so the document's own ``#`` links,
``location.hash``, ``hashchange`` and ``history`` stay inside the frame.
"""

from __future__ import annotations

import re

# The stand-in. ``defineProperty`` on ``window`` is what makes it stick: a plain
# ``window.localStorage = …`` assignment silently fails in a sandboxed frame.
# Each property is defined separately so one hostile/frozen global cannot stop
# the other. A getter installed before the document's script runs wins over the
# browser's throwing accessor.
STORAGE_SHIM = """(function () {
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
})();"""

_SHIM_TAG = f"<script>{STORAGE_SHIM}</script>"

_CHARSET_RE = re.compile(r"<meta[^>]+charset=", re.IGNORECASE)
_HEAD_OPEN_RE = re.compile(r"<head\b[^>]*>", re.IGNORECASE)

# The preview document is served on its own origin. By default it may fetch
# nothing from anywhere and cannot frame the app, so even a hostile document has
# no path to the parent, its cookies or its URL. ``frame-ancestors`` is filled in
# per request: only the web app's own origin may embed it.
#
# THE ONE NETWORK GRANT (plan 2e, the browser half): ``connect-src`` is added
# only for a block that sets ``allow_api``, and only for the app's own origin —
# never a wildcard, never a third party. That grant is half the boundary; the
# other half is the middleware (``plane.middleware.preview_token``), which
# accepts the document's short-lived read-only token for a fixed list of read
# routes and refuses everything else before a view runs. A block without
# ``allow_api`` keeps ``default-src 'none'``: no ``connect-src`` at all, so no
# request leaves the frame whatever the document tries.
PREVIEW_CSP = (
    "default-src 'none'; "
    "style-src 'unsafe-inline'; "
    "script-src 'unsafe-inline' 'unsafe-eval' blob:; "
    "img-src data: blob:; "
    "media-src data: blob:; "
    "font-src data:; "
    "form-action 'none'; "
    "base-uri 'none'; "
    "frame-ancestors {ancestors}{connect}"
)


def preview_csp(allowed_ancestors: list[str], api_origin: str = "") -> str:
    """The document's CSP, frameable by ``allowed_ancestors`` and nothing else.

    ``api_origin`` is the one origin the document may call (``connect-src``) —
    pass it only for a block whose ``allow_api`` is set; an empty string keeps
    the frame offline, which is the default.
    """
    origin = (api_origin or "").strip().rstrip("/")
    connect = f"; connect-src {origin}" if origin else ""
    return PREVIEW_CSP.format(ancestors=" ".join(allowed_ancestors) or "'none'", connect=connect)


def _inject(html: str, fragment: str) -> str:
    """Insert ``fragment`` as early as possible in the document's head."""
    head_open = _HEAD_OPEN_RE.search(html)
    if head_open:
        return f"{html[: head_open.end()]}{fragment}{html[head_open.end() :]}"
    # No <head>: after the doctype (which must stay first) and any <html> tag.
    doctype = re.match(r"\s*<!doctype[^>]*>", html, re.IGNORECASE)
    at = doctype.end() if doctype else 0
    html_tag = re.match(r"\s*<html\b[^>]*>", html[at:], re.IGNORECASE)
    if html_tag:
        at += html_tag.end()
    return f"{html[:at]}{fragment}{html[at:]}"


def prepare_html_document(html: str) -> str:
    """The HTML the preview loads: the file itself plus charset and the shim.

    Both go at the very start of ``<head>`` (or right after the doctype when the
    document has no head), so the stand-in is in place before the first script.
    """
    prefix = "" if _CHARSET_RE.search(html) else '<meta charset="utf-8" />'
    return _inject(html, f"{prefix}{_SHIM_TAG}")
