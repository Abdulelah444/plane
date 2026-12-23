/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useMemo, useRef, useState } from "react";
import type { NodeViewProps } from "@tiptap/react";
import { NodeViewWrapper } from "@tiptap/react";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import { WarningTriangleFilled } from "@makeplane/propel/icons";
import { cn } from "@plane/utils";
// local imports
import type { TDataBlockCommentHandlers } from "./extension";
import type { THtmlBlockTheme } from "./sandbox";
import { readAppTheme } from "./sandbox";
import { hasDiagramSource, mermaidConfigFor, mermaidErrorMessage, parseMermaid } from "./mermaid-diagram";
import type { TMermaidBlockData } from "./types";

type Props = {
  data: TMermaidBlockData;
  editable: boolean;
  onChange: (data: TMermaidBlockData) => void;
  onDelete: () => void;
  /** The block's stable id, set on the wrapper so a thread can be attributed. */
  blockId?: string;
  /** Open comment threads inside this block, for the count badge. */
  threadCount?: number;
  onOpenThreads?: () => void;
};

/** Mermaid's module shape, as much of it as this block uses. */
type TMermaidModule = {
  default: {
    initialize: (config: Record<string, unknown>) => void;
    parse: (text: string) => Promise<unknown>;
    render: (id: string, text: string) => Promise<{ svg: string; bindFunctions?: (element: Element) => void }>;
  };
};

let mermaidModule: Promise<TMermaidModule["default"]> | null = null;

/**
 * Load Mermaid once, on first use.
 *
 * It is a large browser-only bundle, so it is imported lazily and never on the
 * server: a document with no diagram pays nothing, and server-side rendering
 * never tries to evaluate it.
 */
const loadMermaid = (): Promise<TMermaidModule["default"]> => {
  if (!mermaidModule) {
    mermaidModule = import("mermaid").then((module) => (module as unknown as TMermaidModule).default);
  }
  return mermaidModule;
};

/** A DOM id Mermaid can use for its temporary element; unique per render. */
const mermaidId = (): string => `plane-mermaid-${Math.random().toString(36).slice(2, 10)}`;

/** What the last render produced: SVG to show, or the error that stopped it. */
type TRenderState = { svg: string } | { error: string };

/** Render a definition to SVG with Mermaid, returning the failure instead of throwing. */
const renderDiagram = async (diagram: string, theme: THtmlBlockTheme): Promise<TRenderState> => {
  if (!hasDiagramSource(diagram)) return { svg: "" };
  try {
    const mermaid = await loadMermaid();
    mermaid.initialize(mermaidConfigFor(theme));
    const parsed = await parseMermaid(diagram, mermaid.parse);
    if (!parsed.ok) return { error: parsed.error };
    const { svg } = await mermaid.render(mermaidId(), diagram);
    return { svg };
  } catch (error) {
    return { error: mermaidErrorMessage(error) };
  }
};

/**
 * Mermaid diagram: a definition drawn as SVG in the host page.
 *
 * Deliberately not an iframe. Mermaid's output is inert once parsed, and a
 * diagram has to sit on the page's own surface and follow its theme — an iframe
 * would give us neither. A definition that does not parse shows its source and
 * the parse error, never a blank box.
 */
export const MermaidDiagram = (props: Props) => {
  const { data, editable, onChange, onDelete, blockId, threadCount = 0, onOpenThreads } = props;
  const [viewSource, setViewSource] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [draft, setDraft] = useState(data.diagram ?? "");
  const [theme, setTheme] = useState<THtmlBlockTheme>(() => readAppTheme());
  const [state, setState] = useState<TRenderState | null>(null);
  const holderRef = useRef<HTMLDivElement | null>(null);

  // Follow the app's theme the same way the HTML block does (./sandbox owns the
  // channel), so a diagram and an HTML frame never disagree about the theme.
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

  // Re-render whenever the definition or the theme changes. A stale render must
  // never land on a newer one, so each run checks it is still the current one.
  useEffect(() => {
    let live = true;
    const run = async () => {
      const next = await renderDiagram(data.diagram, theme);
      if (live) setState(next);
    };
    void run();
    return () => {
      live = false;
    };
  }, [data.diagram, theme]);

  // Keep the editor's copy of the draft in step when the block changes underneath.
  useEffect(() => {
    setDraft(data.diagram ?? "");
  }, [data.diagram]);

  // Mermaid returns SVG text; insert it as a parsed fragment and drop anything
  // active first, so a hostile definition cannot introduce a script or a handler.
  const svg = state && "svg" in state ? state.svg : "";
  useEffect(() => {
    const holder = holderRef.current;
    if (!holder) return;
    holder.innerHTML = "";
    if (!svg) return;
    const template = document.createElement("template");
    template.innerHTML = svg;
    const fragment = template.content;
    fragment.querySelectorAll("script, foreignObject").forEach((node) => node.remove());
    fragment.querySelectorAll("*").forEach((node) => {
      Array.from(node.attributes).forEach((attribute) => {
        if (/^on/i.test(attribute.name) || attribute.name === "href") node.removeAttribute(attribute.name);
      });
    });
    holder.appendChild(fragment);
  }, [svg]);

  const error = state && "error" in state ? state.error : "";
  const empty = useMemo(() => !hasDiagramSource(data.diagram), [data.diagram]);

  return (
    <NodeViewWrapper className="data-block data-block-mermaid my-3" data-block-kind="mermaid" data-block-id={blockId}>
      <div className="min-w-0 rounded-md border border-subtle">
        <div className="flex flex-wrap items-center gap-2 border-b border-subtle p-2">
          <span className="text-body-sm-medium text-primary">Mermaid diagram</span>
          {data.caption && <span className="text-caption-sm-regular text-tertiary">{data.caption}</span>}
          <div className="ml-auto flex items-center gap-1.5">
            {threadCount > 0 && onOpenThreads && (
              <button
                type="button"
                className="rounded-full bg-accent-subtle px-1.5 py-0.5 text-caption-sm-regular text-accent-primary"
                onClick={onOpenThreads}
              >
                {threadCount} {threadCount === 1 ? "comment" : "comments"}
              </button>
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
              placeholder={"flowchart TD\n  a[Start] --> b[Done]"}
              onChange={(e) => setDraft(e.target.value)}
            />
            {editable && (
              <div className="flex items-center gap-1.5">
                <Button
                  variant="primary"
                  size="sm"
                  stretch="auto"
                  label="Save diagram"
                  onClick={() => onChange({ ...data, diagram: draft })}
                />
                <Button
                  variant="secondary"
                  size="sm"
                  stretch="auto"
                  label="Cancel"
                  onClick={() => {
                    setDraft(data.diagram ?? "");
                    setViewSource(false);
                  }}
                />
              </div>
            )}
          </div>
        ) : error ? (
          <div className="flex flex-col gap-1.5 p-2" role="status">
            <div className="flex items-start gap-1.5 text-caption-sm-regular text-danger-primary">
              <WarningTriangleFilled className="mt-0.5 size-3.5 flex-shrink-0" />
              <div className="min-w-0">
                <span className="text-caption-sm-medium">This diagram could not be drawn.</span>{" "}
                <span className="break-words">{error}</span>
              </div>
            </div>
            {/* The source is always shown next to the error: a parse failure is
                something the person can fix, but only if they can see what broke. */}
            <pre className="font-mono overflow-x-auto rounded-sm border border-subtle bg-layer-2 p-2 text-caption-sm-regular break-words whitespace-pre-wrap text-primary">
              {data.diagram}
            </pre>
          </div>
        ) : empty ? (
          <p className="p-3 text-caption-sm-regular text-tertiary">
            No diagram yet. Use View source to add a Mermaid definition.
          </p>
        ) : (
          // Mermaid output, sanitised above before it reaches the DOM.
          <div
            ref={holderRef}
            className={cn("data-block-mermaid-svg flex justify-center overflow-x-auto p-3")}
            data-mermaid-theme={theme}
          />
        )}

        <div className="flex items-center justify-end gap-2 p-1.5">
          {confirmDelete ? (
            <>
              <span className="mr-auto text-caption-sm-regular text-danger-primary">Delete this diagram?</span>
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

/** The tiptap node view for a Mermaid block. */
export const MermaidBlockView = (props: NodeViewProps) => {
  const data = (props.node.attrs.data as TMermaidBlockData | null) ?? { kind: "mermaid", diagram: "" };
  const blockId = (props.node.attrs.blockId as string) || "";
  const handlers = (props.extension.storage as { handlers?: TDataBlockCommentHandlers } | undefined)?.handlers;
  const threadCount = handlers?.getThreadCount?.(blockId) ?? 0;
  return (
    <MermaidDiagram
      data={data}
      editable={props.editor.isEditable}
      onChange={(next) => props.updateAttributes({ data: next })}
      onDelete={props.deleteNode}
      blockId={blockId}
      threadCount={threadCount}
      onOpenThreads={handlers?.onOpenThreads ? () => handlers.onOpenThreads?.(blockId) : undefined}
    />
  );
};
