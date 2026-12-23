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
import { ArrowCollapseOutline, ArrowExpandOutline, WarningTriangleFilled } from "@makeplane/propel/icons";
// local imports
import { HTML_BLOCK_MESSAGE_KEY, HTML_BLOCK_SANDBOX, buildSrcDoc, withShellMeta } from "./sandbox";
import type { THtmlBlockTheme } from "./sandbox";
import type { THtmlBlockData } from "./types";

export { HTML_BLOCK_SANDBOX, buildSrcDoc, withShellMeta };
export type { THtmlBlockTheme };

type Props = {
  data: THtmlBlockData;
  editable: boolean;
  onChange: (data: THtmlBlockData) => void;
  onDelete: () => void;
};

/**
 * The height the block grows to before it stops growing and scrolls instead.
 * Past this the frame keeps the cap and scrolls internally, with an affordance
 * and an Expand control — a silently clipped visual is worse than a tall one.
 */
export const HTML_BLOCK_MAX_HEIGHT = 1200;

/** What the frame grows to when the reader lifts the cap for this block. */
const EXPANDED_MAX_HEIGHT = 4000;

/** Read the app's theme from the document, without tying the editor to the app's theme library. */
const readAppTheme = (): THtmlBlockTheme => {
  if (typeof document === "undefined") return "light";
  const root = document.documentElement;
  const attribute = root.getAttribute("data-theme") ?? "";
  if (attribute.includes("dark")) return "dark";
  if (attribute.includes("light")) return "light";
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
};

/**
 * HTML block: model-written or hand-written HTML shown in the sandboxed iframe
 * every Plane HTML surface uses. Auto-height up to a cap, a theme taken from the
 * app, an error strip that never unmounts the frame, and a View source toggle.
 */
export const HtmlBlock = (props: Props) => {
  const { data, editable, onChange, onDelete } = props;
  const [viewSource, setViewSource] = useState(false);
  const [height, setHeight] = useState(160);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [draft, setDraft] = useState(data.html);
  const [theme, setTheme] = useState<THtmlBlockTheme>(() => readAppTheme());
  const [expanded, setExpanded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const frameRef = useRef<HTMLIFrameElement | null>(null);

  const cap = expanded ? EXPANDED_MAX_HEIGHT : HTML_BLOCK_MAX_HEIGHT;

  // Follow the app's theme: next-themes writes `data-theme` on <html>, and may
  // also flip it from the system preference without touching the attribute.
  useEffect(() => {
    if (typeof window === "undefined") return;
    const sync = () => setTheme(readAppTheme());
    const observer = new MutationObserver(sync);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    const media = window.matchMedia?.("(prefers-color-scheme: dark)");
    media?.addEventListener?.("change", sync);
    sync();
    return () => {
      observer.disconnect();
      media?.removeEventListener?.("change", sync);
    };
  }, []);

  // Messages from the frame: only height and errors, and only from our frame.
  const onMessage = useCallback((event: MessageEvent) => {
    const payload = event.data as { __planeHtmlBlock?: boolean; height?: number; error?: string } | null;
    if (!payload || payload[HTML_BLOCK_MESSAGE_KEY] !== true) return;
    if (event.source !== frameRef.current?.contentWindow) return;
    if (typeof payload.height === "number" && Number.isFinite(payload.height)) {
      setHeight(Math.max(60, Math.ceil(payload.height)));
    }
    if (typeof payload.error === "string" && payload.error.trim()) setError(payload.error.trim());
  }, []);

  // Listen while mounted, and remove the listener on unmount so a stale block
  // cannot keep resizing after it is deleted.
  useEffect(() => {
    if (typeof window === "undefined") return;
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [onMessage]);

  // A new document starts a new frame: drop the last error and the old size.
  useEffect(() => {
    setError(null);
    setHeight(160);
  }, [data.html]);

  // Push the theme into the live frame when it changes; a freshly built srcDoc
  // already starts with it.
  useEffect(() => {
    const frame = frameRef.current?.contentWindow;
    if (!frame) return;
    try {
      frame.postMessage({ [HTML_BLOCK_MESSAGE_KEY]: true, theme }, "*");
    } catch {
      // A frame that is not there yet picks the theme up from its srcDoc.
    }
  }, [theme]);

  const srcdoc = useMemo(() => buildSrcDoc(data.html, theme), [data.html, theme]);

  const overflow = height > cap;
  const capped = Math.min(height, cap);

  return (
    <NodeViewWrapper className="data-block data-block-html my-3" data-block-kind="htmlBlock">
      <div className="min-w-0 rounded-md border border-subtle">
        <div className="flex flex-wrap items-center gap-2 border-b border-subtle p-2">
          <span className="text-body-sm-medium text-primary">HTML</span>
          <span className="rounded-full bg-warning-subtle px-1.5 py-0.5 text-caption-sm-regular text-warning-primary">
            sandboxed
          </span>
          {overflow && <span className="text-caption-sm-regular text-tertiary">Too tall to show in full here</span>}
          <div className="ml-auto flex flex-wrap items-center gap-1.5">
            {overflow && (
              <Button
                variant="secondary"
                size="sm"
                stretch="auto"
                label={expanded ? "Collapse" : "Expand"}
                icon={expanded ? <ArrowCollapseOutline /> : <ArrowExpandOutline />}
                iconPosition="start"
                onClick={() => setExpanded((value) => !value)}
              />
            )}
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
          <>
            {error && (
              <div
                role="status"
                className="flex items-start gap-1.5 border-b border-subtle bg-danger-subtle px-2 py-1.5 text-caption-sm-regular text-danger-primary"
              >
                <WarningTriangleFilled className="mt-0.5 size-3.5 flex-shrink-0" />
                <div className="min-w-0">
                  <span className="text-caption-sm-medium">This visual failed to load.</span>{" "}
                  <span className="font-mono break-words">{error}</span>
                </div>
              </div>
            )}
            <div className="relative">
              <iframe
                ref={frameRef}
                title="HTML block"
                // Never add allow-same-origin: that would hand the app's origin to
                // whatever HTML the block holds. See ./sandbox.
                sandbox={HTML_BLOCK_SANDBOX}
                srcDoc={srcdoc}
                className="block w-full border-0 bg-surface-1"
                style={{ height: capped }}
                data-plane-html-theme={theme}
              />
              {overflow && !expanded && (
                // The frame scrolls inside the cap; say so instead of cutting the
                // document off without a word.
                <div
                  aria-hidden
                  className="pointer-events-none absolute inset-x-0 bottom-0 flex h-10 items-end justify-center bg-gradient-to-t from-surface-1 to-transparent pb-1 text-caption-xs-regular text-tertiary"
                >
                  Scrolls inside · Expand above
                </div>
              )}
            </div>
          </>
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
