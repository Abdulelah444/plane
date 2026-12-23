/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { observer } from "mobx-react";
// plane imports
import { HTML_BLOCK_MESSAGE_KEY, HTML_BLOCK_SANDBOX, buildSrcDoc, readAppTheme } from "@plane/editor";
import type { THtmlBlockTheme } from "@plane/editor";
import { cn } from "@plane/utils";

type Props = {
  /** The block's document: a complete HTML document, or a fragment. */
  source?: string;
  /**
   * A document served from its own URL instead of `source` — a Vault document,
   * where the server supplies the shell and the frame navigates its own
   * `#fragment`. A frame with a `src` ignores `srcDoc`, so exactly one is used.
   */
  src?: string | null;
  /** The block's own frame height, when it has one, in px. */
  minHeight?: number;
  /** What the frame holds. It is the block's caption, shown above the frame. */
  title?: string;
  /** Controls the host puts on the title line (a Place menu, say). */
  actions?: ReactNode;
  /**
   * Let the host own the frame's size — a fixed viewport that scrolls, rather
   * than a block that grows to fit its document.
   */
  fill?: boolean;
  className?: string;
};

/** The height a frame starts at, before its document has measured itself. */
const INITIAL_HEIGHT = 160;

/** The cap a frame grows to before it scrolls inside instead. */
const MAX_HEIGHT = 1200;

/** What the reader gets when they lift the cap for this frame. */
const EXPANDED_MAX_HEIGHT = 4000;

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
  const { source, src, minHeight, title, actions, fill = false, className } = props;
  // The theme comes from the one channel `@plane/editor` owns (`readAppTheme`),
  // so a frame and a Mermaid diagram never disagree about it.
  const [theme, setTheme] = useState<THtmlBlockTheme>(() => readAppTheme());
  const [height, setHeight] = useState(INITIAL_HEIGHT);
  const [expanded, setExpanded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const frameRef = useRef<HTMLIFrameElement | null>(null);

  // A block that asked to start taller than the default cap grows the cap.
  const cap = expanded ? EXPANDED_MAX_HEIGHT : Math.max(MAX_HEIGHT, minHeight ?? 0);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const sync = () => setTheme(readAppTheme());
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
  }, [source, src]);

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

  const srcDoc = useMemo(() => (src ? "" : buildSrcDoc(source ?? "", theme)), [source, src, theme]);
  const capped = Math.max(minHeight ?? 0, Math.min(height, cap));
  const overflow = !fill && height > cap;

  if (!src && !(source ?? "").trim()) {
    return <p className="p-2 text-caption-sm-regular text-tertiary">No document yet.</p>;
  }

  return (
    <div className={cn("min-w-0", fill && "h-full", className)}>
      {(title || actions) && (
        <div className="mb-1 flex flex-wrap items-center gap-1.5 text-caption-sm-regular text-tertiary">
          {title && <span className="min-w-0 truncate">{title}</span>}
          {actions && <span className="ml-auto flex items-center gap-1">{actions}</span>}
        </div>
      )}
      {error && (
        <div
          role="status"
          className="mb-1 flex items-start gap-1.5 rounded-sm bg-danger-subtle px-2 py-1 text-caption-sm-regular text-danger-primary"
        >
          <span className="text-caption-sm-medium">This visual failed to load.</span>{" "}
          <span className="font-mono break-words">{error}</span>
        </div>
      )}
      <div className={fill ? "relative h-full" : "relative"}>
        <iframe
          ref={frameRef}
          title="Visual"
          // Never add allow-same-origin: that would hand the app's origin to the
          // document. See the sandbox module in @plane/editor.
          sandbox={HTML_BLOCK_SANDBOX}
          {...(src ? { src, key: src } : { srcDoc })}
          className="block w-full border-0 bg-surface-1"
          style={fill ? { height: "100%", minHeight: minHeight ?? "100%" } : { height: capped }}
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
