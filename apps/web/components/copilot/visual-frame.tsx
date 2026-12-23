/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { observer } from "mobx-react";
// plane imports
import { HTML_BLOCK_MESSAGE_KEY, HTML_BLOCK_SANDBOX, buildSrcDoc } from "@plane/editor";
import type { THtmlBlockTheme } from "@plane/editor";
import { cn } from "@plane/utils";

type Props = {
  /** The block's document: a complete HTML document, or a fragment. */
  source: string;
  /** The block's own frame height, when it has one, in px. */
  minHeight?: number;
  /** What the frame holds. It is the block's caption, shown above the frame. */
  title?: string;
  className?: string;
};

/** The height a frame starts at, before its document has measured itself. */
const INITIAL_HEIGHT = 160;

/** The cap a frame grows to before it scrolls inside instead. */
const MAX_HEIGHT = 1200;

/** What the reader gets when they lift the cap for this frame. */
const EXPANDED_MAX_HEIGHT = 4000;

/**
 * The app's current theme, read from the document itself.
 *
 * The same channel the editor's sandbox module reads (`readAppTheme` in
 * `@plane/editor`): next-themes writes `data-theme` on `<html>`, and when that
 * names neither theme the system preference decides. It is mirrored here
 * because the editor's copy is not part of its built output.
 */
const currentTheme = (): THtmlBlockTheme => {
  if (typeof document === "undefined") return "light";
  const attribute = document.documentElement.getAttribute("data-theme") ?? "";
  if (attribute.includes("dark")) return "dark";
  if (attribute.includes("light")) return "light";
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return "light";
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
};

/**
 * One sandboxed frame for a visual, on every surface outside the editor.
 *
 * The editor's HTML block, the Copilot's template-generation preview and any
 * other preview of a generated document show it the same way: through the shared
 * sandbox contract in `@plane/editor` (`buildSrcDoc` — the storage shim, height
 * and error reporting, the app's theme). This component is that frame. It never
 * adds `allow-same-origin`, it follows the app's theme, it grows to the
 * document's own height up to a cap, and a document that throws gets a strip
 * instead of a blank box.
 */
export const VisualFrame = observer(function VisualFrame(props: Props) {
  const { source, minHeight, title, className } = props;
  const [theme, setTheme] = useState<THtmlBlockTheme>(() => currentTheme());
  const [height, setHeight] = useState(INITIAL_HEIGHT);
  const [expanded, setExpanded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const frameRef = useRef<HTMLIFrameElement | null>(null);

  // A block that asked to start taller than the default cap grows the cap.
  const cap = expanded ? EXPANDED_MAX_HEIGHT : Math.max(MAX_HEIGHT, minHeight ?? 0);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const sync = () => setTheme(currentTheme());
    const themeWatch = new MutationObserver(sync);
    themeWatch.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    const media = typeof window.matchMedia === "function" ? window.matchMedia("(prefers-color-scheme: dark)") : null;
    media?.addEventListener?.("change", sync);
    sync();
    return () => {
      themeWatch.disconnect();
      media?.removeEventListener?.("change", sync);
    };
  }, []);

  // Messages from the frame: height and errors, and only from our own frame.
  const onMessage = useCallback((event: MessageEvent) => {
    const payload = event.data as { [HTML_BLOCK_MESSAGE_KEY]?: boolean; height?: number; error?: string } | null;
    if (!payload || payload[HTML_BLOCK_MESSAGE_KEY] !== true) return;
    if (frameRef.current && event.source !== frameRef.current.contentWindow) return;
    if (typeof payload.height === "number" && Number.isFinite(payload.height)) {
      setHeight(Math.max(60, Math.ceil(payload.height)));
    }
    if (typeof payload.error === "string" && payload.error.trim()) setError(payload.error.trim());
  }, []);

  useEffect(() => {
    if (typeof window === "undefined") return;
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [onMessage]);

  // A new document is a new frame: forget the last error and the old size.
  useEffect(() => {
    setError(null);
    setHeight(INITIAL_HEIGHT);
  }, [source]);

  // Push the theme into the live frame when it changes; a fresh srcDoc already
  // starts with it.
  useEffect(() => {
    const frame = frameRef.current?.contentWindow;
    if (!frame) return;
    try {
      frame.postMessage({ [HTML_BLOCK_MESSAGE_KEY]: true, theme }, "*");
    } catch {
      // A frame that is not there yet picks the theme up from its srcDoc.
    }
  }, [theme]);

  const srcDoc = useMemo(() => buildSrcDoc(source, theme), [source, theme]);
  const capped = Math.max(minHeight ?? 0, Math.min(height, cap));
  const overflow = height > cap;

  if (!source.trim()) {
    return <p className="p-2 text-caption-sm-regular text-tertiary">No document yet.</p>;
  }

  return (
    <div className={cn("min-w-0", className)}>
      {title && <p className="mb-1 text-caption-sm-regular text-tertiary">{title}</p>}
      {error && (
        <div
          role="status"
          className="mb-1 flex items-start gap-1.5 rounded-sm bg-danger-subtle px-2 py-1 text-caption-sm-regular text-danger-primary"
        >
          <span className="text-caption-sm-medium">This visual failed to load.</span>{" "}
          <span className="font-mono break-words">{error}</span>
        </div>
      )}
      <div className="relative">
        <iframe
          ref={frameRef}
          title="Visual"
          // Never add allow-same-origin: that would hand the app's origin to the
          // document. See the sandbox module in @plane/editor.
          sandbox={HTML_BLOCK_SANDBOX}
          srcDoc={srcDoc}
          className="block w-full border-0 bg-surface-1"
          style={{ height: capped }}
        />
        {overflow && !expanded && (
          <button
            type="button"
            className="absolute inset-x-0 bottom-0 flex h-8 items-end justify-center pb-1 text-caption-xs-regular text-tertiary"
            onClick={() => setExpanded(true)}
          >
            Scrolls inside · Show in full
          </button>
        )}
      </div>
      {overflow && expanded && (
        <button
          type="button"
          className="mt-1 text-caption-xs-regular text-tertiary hover:text-primary"
          onClick={() => setExpanded(false)}
        >
          Collapse
        </button>
      )}
    </div>
  );
});
