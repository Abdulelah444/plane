/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { NodeViewProps } from "@tiptap/react";
import { NodeViewWrapper } from "@tiptap/react";
// plane imports
import { Button } from "@makeplane/propel/components/button";
// local imports
import type { THtmlBlockData } from "./types";

type Props = {
  data: THtmlBlockData;
  editable: boolean;
  onChange: (data: THtmlBlockData) => void;
  onDelete: () => void;
};

/**
 * The sandbox the block's HTML runs in.
 *
 * `allow-scripts` lets inline and CDN scripts run; `allow-same-origin` is
 * deliberately absent, so the frame has an opaque origin and can never read the
 * app's cookies, storage or DOM — the same contract the vault preview uses.
 */
export const HTML_BLOCK_SANDBOX = "allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox";

const MAX_HEIGHT = 1200;

/** Insert the charset/base the document needs without breaking its doctype. */
export const withShellMeta = (html: string): string => {
  const hasBase = /<base\b/i.test(html);
  const hasCharset = /<meta[^>]+charset=/i.test(html);
  if (hasBase && hasCharset) return html;

  const doctype = html.match(/^\s*(<!doctype[^>]*>)/i);
  const head = doctype ? doctype[0] : "";
  const rest = doctype ? html.slice(head.length) : html;
  const injections = `${hasCharset ? "" : '<meta charset="utf-8" />'}${hasBase ? "" : '<base target="_blank" />'}`;
  return `${head}${injections}${rest}`;
};

/**
 * Report the frame's content height back to the block so it grows to fit.
 * A script inside the sandbox may only postMessage; it cannot reach the parent
 * DOM, and the parent only reads a number.
 */
const HEIGHT_SCRIPT = `<script>
(function () {
  function send() {
    try {
      var h = Math.max(
        document.documentElement ? document.documentElement.scrollHeight : 0,
        document.body ? document.body.scrollHeight : 0
      );
      parent.postMessage({ __planeHtmlBlock: true, height: h }, "*");
    } catch (e) {}
  }
  window.addEventListener("load", send);
  window.addEventListener("resize", send);
  if (window.ResizeObserver) {
    try { new ResizeObserver(send).observe(document.documentElement); } catch (e) {}
  }
  send();
  setTimeout(send, 150);
})();
</script>`;

export const buildSrcDoc = (html: string): string => {
  const shelled = withShellMeta(html || "");
  return /<\/body>/i.test(shelled)
    ? shelled.replace(/<\/body>/i, `${HEIGHT_SCRIPT}</body>`)
    : `${shelled}${HEIGHT_SCRIPT}`;
};

/**
 * HTML block: model-written or hand-written HTML shown in the same sandboxed
 * iframe the vault preview uses. Auto-height, with a View source toggle.
 */
export const HtmlBlock = (props: Props) => {
  const { data, editable, onChange, onDelete } = props;
  const [viewSource, setViewSource] = useState(false);
  const [height, setHeight] = useState(160);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [draft, setDraft] = useState(data.html);
  const frameRef = useRef<HTMLIFrameElement | null>(null);

  // The frame messages its height; nothing else from it is trusted.
  const onMessage = useCallback((event: MessageEvent) => {
    const payload = event.data as { __planeHtmlBlock?: boolean; height?: number } | null;
    if (!payload || payload.__planeHtmlBlock !== true || typeof payload.height !== "number") return;
    if (event.source !== frameRef.current?.contentWindow) return;
    setHeight(Math.min(MAX_HEIGHT, Math.max(60, Math.ceil(payload.height))));
  }, []);

  // Listen while mounted, and remove the listener on unmount so a stale block
  // cannot keep resizing after it is deleted.
  useEffect(() => {
    if (typeof window === "undefined") return;
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [onMessage]);

  const srcdoc = useMemo(() => buildSrcDoc(data.html), [data.html]);

  return (
    <NodeViewWrapper className="data-block data-block-html my-3" data-block-kind="htmlBlock">
      <div className="min-w-0 rounded-md border border-subtle">
        <div className="flex flex-wrap items-center gap-2 border-b border-subtle p-2">
          <span className="text-body-sm-medium text-primary">HTML</span>
          <span className="rounded-full bg-warning-subtle px-1.5 py-0.5 text-caption-sm-regular text-warning-primary">
            sandboxed
          </span>
          <div className="ml-auto flex flex-wrap items-center gap-1.5">
            {editable && (
              <Button
                variant="secondary"
                size="sm"
                stretch="auto"
                label={viewSource ? "Preview" : "View source"}
                onClick={() => setViewSource((value) => !value)}
              />
            )}
          </div>
        </div>

        {viewSource ? (
          <div className="flex flex-col gap-1.5 p-2">
            <textarea
              className="font-mono min-h-32 w-full rounded-sm border border-subtle bg-layer-2 p-2 text-caption-sm-regular text-primary outline-none focus:border-accent-strong"
              spellCheck={false}
              value={draft}
              placeholder="<p>Any HTML…</p>"
              onChange={(e) => setDraft(e.target.value)}
            />
            {editable && (
              <div className="flex items-center gap-1.5">
                <Button
                  variant="primary"
                  size="sm"
                  stretch="auto"
                  label="Save HTML"
                  onClick={() => onChange({ ...data, html: draft })}
                />
                <Button
                  variant="secondary"
                  size="sm"
                  stretch="auto"
                  label="Cancel"
                  onClick={() => {
                    setDraft(data.html);
                    setViewSource(false);
                  }}
                />
              </div>
            )}
          </div>
        ) : data.html ? (
          <iframe
            ref={frameRef}
            title="HTML block"
            // Never add allow-same-origin: that would hand the app's origin to
            // whatever HTML the block holds.
            sandbox={HTML_BLOCK_SANDBOX}
            srcDoc={srcdoc}
            className="block w-full border-0 bg-white"
            style={{ height }}
          />
        ) : (
          <p className="p-3 text-caption-sm-regular text-tertiary">No HTML yet. Use View source to add some.</p>
        )}

        <div className="flex items-center justify-end gap-2 p-1.5">
          {confirmDelete ? (
            <>
              <span className="mr-auto text-caption-sm-regular text-danger-primary">Delete this HTML block?</span>
              <Button
                variant="secondary"
                size="sm"
                stretch="auto"
                label="Cancel"
                onClick={() => setConfirmDelete(false)}
              />
              <Button variant="danger" size="sm" stretch="auto" label="Delete" onClick={onDelete} />
            </>
          ) : (
            editable && (
              <Button
                variant="secondary"
                size="sm"
                stretch="auto"
                label="Delete block"
                onClick={() => setConfirmDelete(true)}
              />
            )
          )}
        </div>
      </div>
    </NodeViewWrapper>
  );
};

/** The tiptap node view for an HTML block. */
export const HtmlBlockView = (props: NodeViewProps) => {
  const data = (props.node.attrs.data as THtmlBlockData | null) ?? { kind: "htmlBlock", html: "" };
  return (
    <HtmlBlock
      data={data}
      editable={props.editor.isEditable}
      onChange={(next) => props.updateAttributes({ data: next })}
      onDelete={props.deleteNode}
    />
  );
};
