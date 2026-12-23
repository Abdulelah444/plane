/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
// local imports
import type { THtmlBlockTheme } from "./sandbox";
import { readAppTheme } from "./sandbox";
import { hasDiagramSource, mermaidConfigFor, mermaidErrorMessage, parseMermaid } from "./mermaid-diagram";

/**
 * Mermaid, drawn in the host document — the one renderer every surface shares.
 *
 * The editor's Mermaid block, the copilot chat and any other preview of a
 * diagram all draw through this component, so a definition looks the same
 * wherever it is shown and follows the same theme. It is deliberately not an
 * iframe: once Mermaid has parsed a definition its output is inert SVG, and a
 * diagram has to sit on the page's own surface.
 *
 * The source is always shown next to a parse error. A definition that does not
 * parse is something a person can fix — but only if they can see what broke.
 */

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
 * server: a surface with no diagram pays nothing, and server-side rendering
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
export type TMermaidRenderState = { svg: string } | { error: string };

/** Render a definition to SVG with Mermaid, returning the failure instead of throwing. */
export const renderMermaidDiagram = async (diagram: string, theme: THtmlBlockTheme): Promise<TMermaidRenderState> => {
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

type Props = {
  /** The Mermaid source. */
  diagram: string;
  /**
   * The block governed the diagram. A non-editable block (the chat, a preview)
   * hides the source toggle; the editor shows it.
   */
  editable?: boolean;
  /** Renders the source editor under the toggle, when the surface has one. */
  sourceEditor?: ReactNode;
  /** What the viewer calls a preview: swap between the drawing and the source. */
  viewSource?: boolean;
  onViewSourceChange?: (value: boolean) => void;
  /** Extra controls for the host's own header row. */
  actions?: ReactNode;
  className?: string;
};

/**
 * The diagram itself: a themed, auto-rendering Mermaid drawing with its source
 * on demand and an honest error surface.
 */
export const MermaidDiagramView = (props: Props) => {
  const { diagram, editable = false, sourceEditor, viewSource, onViewSourceChange, actions, className } = props;
  const [localViewSource, setLocalViewSource] = useState(false);
  const [theme, setTheme] = useState<THtmlBlockTheme>(() => readAppTheme());
  const [state, setState] = useState<TMermaidRenderState | null>(null);
  const holderRef = useRef<HTMLDivElement | null>(null);

  const showingSource = viewSource ?? localViewSource;
  const setShowingSource = onViewSourceChange ?? setLocalViewSource;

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
      const next = await renderMermaidDiagram(diagram, theme);
      if (live) setState(next);
    };
    void run();
    return () => {
      live = false;
    };
  }, [diagram, theme]);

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
  const empty = useMemo(() => !hasDiagramSource(diagram), [diagram]);

  return (
    <div
      className={className ? `min-w-0 ${className}` : "min-w-0"}
      data-plane-mermaid-theme={theme}
      data-mermaid-status={error ? "error" : empty ? "empty" : state ? "drawn" : "drawing"}
    >
      {(editable || actions) && (
        <div className="flex flex-wrap items-center justify-end gap-1.5 pb-1">
          {actions}
          {editable && (
            <button
              type="button"
              className="rounded-sm border border-subtle bg-layer-1 px-1.5 py-0.5 text-caption-sm-regular text-tertiary hover:text-primary"
              onClick={() => setShowingSource(!showingSource)}
            >
              {showingSource ? "Preview" : "View source"}
            </button>
          )}
        </div>
      )}

      {showingSource ? (
        (sourceEditor ?? (
          <pre className="font-mono overflow-x-auto rounded-sm border border-subtle bg-layer-2 p-2 text-caption-sm-regular whitespace-pre-wrap text-primary">
            {diagram}
          </pre>
        ))
      ) : error ? (
        <div className="flex flex-col gap-1.5" role="status">
          <div className="text-caption-sm-regular text-danger-primary">
            <span className="text-caption-sm-medium">This diagram could not be drawn.</span>{" "}
            <span className="break-words">{error}</span>
          </div>
          {/* The source is always shown next to the error: a parse failure is
              something the person can fix, but only if they can see what broke. */}
          <pre className="font-mono overflow-x-auto rounded-sm border border-subtle bg-layer-2 p-2 text-caption-sm-regular break-words whitespace-pre-wrap text-primary">
            {diagram}
          </pre>
        </div>
      ) : empty ? (
        <p className="text-caption-sm-regular text-tertiary">
          No diagram yet. Use View source to add a Mermaid definition.
        </p>
      ) : (
        // Mermaid output, sanitised above before it reaches the DOM.
        <div
          ref={holderRef}
          className="data-block-mermaid-svg flex justify-center overflow-x-auto py-1"
          data-mermaid-theme={theme}
        />
      )}
    </div>
  );
};
