/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useState } from "react";
// local imports
import { useElementSize } from "./use-element-size";

const VIRTUAL_WIDTH = 1280;

type Props = {
  html: string;
  /** Full screen renders at real width (no scaling down). */
  fullscreen: boolean;
};

/** A small two-state toggle (Fit / 100%) and a View source switch. */
function Toggle(props: { options: string[]; value: number; onChange: (i: number) => void }) {
  const { options, value, onChange } = props;
  return (
    <div className="flex items-center rounded-sm border border-subtle bg-layer-1 p-0.5">
      {options.map((label, index) => (
        <button
          key={label}
          type="button"
          className={
            index === value
              ? "rounded-xs bg-accent-subtle px-2 py-0.5 text-caption-sm-regular text-accent-primary"
              : "px-2 py-0.5 text-caption-sm-regular text-tertiary hover:text-primary"
          }
          onClick={() => onChange(index)}
        >
          {label}
        </button>
      ))}
    </div>
  );
}

/**
 * Prepare the sandboxed document's HTML: add a charset when missing, and — the
 * key part — never inject a ``<base>``. A ``<base target>`` rewrites every
 * relative link (and ``#x``) against the injected target, which is what made
 * ``#anchor`` navigation escape the preview and rewrite the parent page's URL.
 */
export function prepareHtml(html: string): string {
  const hasCharset = /<meta[^>]+charset=/i.test(html);
  const doctype = html.match(/^\s*(<!doctype[^>]*>)/i);
  const head = doctype ? doctype[0] : "";
  const rest = doctype ? html.slice(doctype[0].length) : html;
  return `${head}${hasCharset ? "" : '<meta charset="utf-8" />'}${rest}`;
}

/**
 * Build the object URL for the sandboxed document's HTML. A ``blob:`` URL gives
 * the document an address of its own, so ``#anchor`` links, ``location.hash``,
 * ``hashchange`` and ``history`` all resolve *inside* the frame instead of
 * against the parent page's URL. The URL is revoked when the preview closes or
 * the file changes.
 */
function buildDocumentUrl(html: string): string {
  const documentHtml = prepareHtml(html);
  return URL.createObjectURL(new Blob([documentHtml], { type: "text/html" }));
}

/**
 * Sandboxed HTML preview. The document renders at a virtual desktop width and is
 * scaled to fit the panel; its own ``#``-only navigation works inside the frame
 * (loaded from a blob URL), and only links to another site open in a new tab.
 * The frame keeps an opaque origin (no ``allow-same-origin``) so it can never
 * touch the app's cookies or DOM.
 */
export function HtmlPreview(props: Props) {
  const { html, fullscreen } = props;
  const [fit, setFit] = useState(true);
  const [viewSource, setViewSource] = useState(false);
  const { ref, width, height } = useElementSize<HTMLDivElement>();

  // Fit renders at 1280px, scaled down to the panel width; 100% and fullscreen
  // render at the panel's real width.
  const effectiveFit = fit && !fullscreen;
  const scale = effectiveFit && width > 0 ? Math.min(1, width / VIRTUAL_WIDTH) : 1;

  // The document's own URL, rebuilt when the file changes and revoked when the
  // preview closes or the file swaps.
  const [documentUrl, setDocumentUrl] = useState<string | null>(null);
  useEffect(() => {
    const url = buildDocumentUrl(html);
    setDocumentUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [html]);

  const iframeStyle: React.CSSProperties = effectiveFit
    ? {
        width: VIRTUAL_WIDTH,
        height: height > 0 ? Math.ceil(height / scale) : "100%",
        transform: `scale(${scale})`,
        transformOrigin: "0 0",
      }
    : { width: width > 0 ? width : "100%", height: "100%" };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-subtle bg-surface-1 px-2 py-1.5">
        <Toggle options={["Fit", "100%"]} value={effectiveFit ? 0 : 1} onChange={(i) => setFit(i === 0)} />
        <button
          type="button"
          className="rounded-sm px-2 py-1 text-caption-sm-regular text-tertiary hover:bg-layer-1 hover:text-primary"
          onClick={() => setViewSource((v) => !v)}
        >
          {viewSource ? "Preview" : "View source"}
        </button>
      </div>
      {viewSource ? (
        <pre className="min-h-0 grow overflow-auto bg-layer-2 p-4 text-caption-sm-regular text-secondary">
          <code>{html}</code>
        </pre>
      ) : (
        <div ref={ref} className="min-h-0 grow bg-white">
          <iframe
            title="HTML preview"
            // Scripts and forms run; links to another site open in a real new
            // tab via allow-popups + allow-popups-to-escape-sandbox. No
            // allow-same-origin (the frame keeps an opaque origin) and no
            // allow-top-navigation, so nothing inside the frame can change the
            // parent page's URL or trigger the app's router.
            sandbox="allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox"
            src={documentUrl ?? undefined}
            className="h-full w-full border-0"
            style={iframeStyle}
          />
        </div>
      )}
    </div>
  );
}
