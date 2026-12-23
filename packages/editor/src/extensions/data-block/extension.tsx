/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type React from "react";
import { mergeAttributes, Node } from "@tiptap/core";
import { NodeViewWrapper, ReactNodeViewRenderer } from "@tiptap/react";
import type { NodeViewProps } from "@tiptap/react";
// types
import { CardsBlockView } from "./cards";
import { ChartBlock } from "./chart";
import { DataTableBlockView } from "./data-table";
import { CoverageBlockView } from "./coverage";
import type { TDocumentSource } from "./document-url";
import type { IVisualPlacePort } from "./place-port";
import { HtmlBlockView } from "./html-block";
import { MermaidDiagram, MermaidBlockView } from "./mermaid";
import { RelationsBlockView } from "./relations";
import { ChecksBlockView, OpenQuestionsBlockView } from "./questions-checks";
import type { TChartBlockData, TDataBlockData, TDataBlockType, THtmlBlockData, TMermaidBlockData } from "./types";
import { dataBlockToHtml, emptyBlockData, escapeBlockAttr, newBlockId, visualKindOf } from "./types";

export const DATA_BLOCK_ATTR = "data-block";
export const BLOCK_KIND_ATTR = "data-block-kind";
export const BLOCK_ID_ATTR = "data-block-id";
export const BLOCK_DATA_ATTR = "data-block-data";
export const DATA_BLOCK_NODE_NAME = "dataBlock";

declare module "@tiptap/core" {
  interface Commands<ReturnType> {
    dataBlock: {
      /** Insert a data block at the cursor. */
      insertDataBlock: (props: { kind: TDataBlockType; data?: TDataBlockData; blockId?: string }) => ReturnType;
      /** Replace one block's data by its block id. */
      updateDataBlock: (props: { blockId: string; data: TDataBlockData }) => ReturnType;
    };
  }
}

/**
 * Read a stored block's JSON. The attribute holds JSON *text*, so the saved HTML
 * stays a plain document, and a corrupt value degrades to null instead of
 * throwing inside the editor.
 */
export const parseBlockData = (value: unknown): TDataBlockData | null => {
  if (typeof value === "string") {
    try {
      return JSON.parse(value) as TDataBlockData;
    } catch {
      return null;
    }
  }
  return (value as TDataBlockData) ?? null;
};

/**
 * Decode a block's plain HTML fallback back into data.
 *
 * Readers (exports, the API, the Copilot) only ever see this HTML. Re-opening a
 * *published export* in the editor therefore has to reconstruct the block, so
 * the fallback shape is itself the contract: an h3 "R1. Title" plus a field
 * table for cards, a header table for a data table, etc.
 */
export const dataFromFallbackElement = (element: HTMLElement): TDataBlockData | null => {
  const kind = element.getAttribute(BLOCK_KIND_ATTR) as TDataBlockType | null;
  if (kind) {
    const data = parseBlockData(element.getAttribute(BLOCK_DATA_ATTR));
    if (data) return data;
  }
  return null;
};

/**
 * What an `htmlBlock` node holds. That node has always been one node with
 * several contents (see `TVisualKind` in ./types); this maps the stored payload
 * to the view that draws it, so a visual saved inside an `htmlBlock` draws with
 * its own view even though it is not its own node kind.
 */
const HtmlBlockOrVisualView = (props: NodeViewProps) => {
  const data = props.node.attrs.data as TDataBlockData | null;
  if (data && data.kind === "htmlBlock") {
    const visual = visualKindOf(data);
    // The payload is still declared `kind: "htmlBlock"`; the visual content it
    // carries is not part of that type, so read it through a shape that drops
    // the discriminant rather than inventing a second payload type.
    const visualData = data as unknown as Omit<THtmlBlockData, "kind"> &
      Partial<Omit<TChartBlockData, "kind">> &
      Partial<Omit<TMermaidBlockData, "kind">>;
    const spec = visualData.spec;
    const blockId = (props.node.attrs.blockId as string) || "";
    const handlers = commentHandlersOf(props);
    if (visual === "chart" && spec) {
      return (
        <ChartBlock
          data={{ kind: "chart", spec, caption: data.caption }}
          editable={false}
          onDelete={props.deleteNode}
          blockId={blockId}
          threadCount={handlers?.getThreadCount?.(blockId) ?? 0}
        />
      );
    }
    if (visual === "mermaid") {
      // Show the definition with the diagram view rather than handing it to the
      // iframe, which would draw the raw Mermaid text.
      const diagram = visualData.diagram ?? "";
      return (
        <MermaidDiagram
          data={{ kind: "mermaid", diagram, caption: data.caption, title: data.title }}
          editable={props.editor.isEditable}
          onChange={(next) => props.updateAttributes({ data: { ...(data as object), ...next } })}
          onDelete={props.deleteNode}
          blockId={blockId}
          threadCount={handlers?.getThreadCount?.(blockId) ?? 0}
          onOpenThreads={handlers?.onOpenThreads ? () => handlers.onOpenThreads?.(blockId) : undefined}
        />
      );
    }
  }
  return <HtmlBlockView {...props} documentSource={documentSourceOf(props)} place={placePortOf(props)} />;
};

/** The host's comment plumbing, read off the extension's storage. */
const commentHandlersOf = (props: NodeViewProps): TDataBlockCommentHandlers | undefined =>
  (props.extension.storage as { handlers?: TDataBlockCommentHandlers } | undefined)?.handlers;

/** The workspace / project this editor shows, read off the extension's storage. */
const documentSourceOf = (props: NodeViewProps): TDocumentSource | undefined =>
  (props.extension.storage as { documentSource?: TDocumentSource } | undefined)?.documentSource;

/** How the host places a document elsewhere, read off the extension's storage. */
const placePortOf = (props: NodeViewProps): IVisualPlacePort | undefined =>
  (props.extension.storage as { place?: IVisualPlacePort } | undefined)?.place;

/**
 * The component that draws each block kind. A kind with no entry falls back to
 * its plain HTML, so a new block type degrades instead of vanishing.
 */
const BLOCK_RENDERERS: Partial<Record<TDataBlockType, (props: NodeViewProps) => React.ReactElement>> = {
  cards: CardsBlockView,
  dataTable: DataTableBlockView,
  openQuestions: OpenQuestionsBlockView,
  checks: ChecksBlockView,
  coverage: CoverageBlockView,
  relations: RelationsBlockView,
  htmlBlock: HtmlBlockOrVisualView,
  mermaid: MermaidBlockView,
};

/** Host-supplied comment plumbing for data blocks (count badge + open threads). */
export type TDataBlockCommentHandlers = {
  getThreadCount?: (blockId: string) => number;
  onOpenThreads?: (blockId: string) => void;
};

/**
 * What the extension is given at construction.
 *
 * `handlers` is the host's comment plumbing; `documentSource` is the workspace
 * and project the editor is showing, which is what resolves an HTML block's
 * Vault reference to its document URL (see ./document-url). Kept as options
 * rather than a module global so two editors on different projects in one page
 * each resolve their own.
 */
export type TDataBlockExtensionOptions = {
  handlers?: TDataBlockCommentHandlers;
  documentSource?: TDocumentSource;
  /**
   * How the app places an HTML block's document elsewhere (another work item, a
   * page, the Vault). An editor written by a surface that cannot write leaves it
   * out, and its blocks then simply offer no Place action.
   */
  place?: IVisualPlacePort;
};

/** The options, in either shape: `{ handlers, documentSource }` or bare handlers. */
type TDataBlockExtensionArgs = TDataBlockExtensionOptions | TDataBlockCommentHandlers;

export const DataBlockExtension = (options?: TDataBlockExtensionArgs) =>
  createDataBlockNode(
    // The historical call shape took the handlers alone (`DataBlockExtension(handlers)`);
    // still accepted so every existing caller keeps working.
    isOptionsObject(options) ? options : { handlers: options }
  );

/** Whether a call passed `{ handlers, documentSource }` rather than bare handlers. */
const isOptionsObject = (value?: TDataBlockExtensionArgs): value is TDataBlockExtensionOptions =>
  Boolean(value) &&
  ("handlers" in (value as object) || "documentSource" in (value as object) || "place" in (value as object));

const createDataBlockNode = (options: TDataBlockExtensionOptions) =>
  Node.create({
    name: DATA_BLOCK_NODE_NAME,
    group: "block",
    // Atomic: no editable text inside. The JSON is edited through a form, so a
    // collaborative merge applies a block edit as one unit and can never
    // half-merge two people's versions.
    atom: true,
    selectable: true,
    draggable: true,
    isolating: false,

    addStorage() {
      return { handlers: options.handlers, documentSource: options.documentSource, place: options.place } as {
        handlers?: TDataBlockCommentHandlers;
        documentSource?: TDocumentSource;
        place?: IVisualPlacePort;
      };
    },

    addAttributes() {
      return {
        kind: {
          default: "cards" as TDataBlockType,
          parseHTML: (element: HTMLElement) => element.getAttribute(BLOCK_KIND_ATTR) || "cards",
          renderHTML: (attributes: Record<string, unknown>) => ({ [BLOCK_KIND_ATTR]: attributes.kind }),
        },
        blockId: {
          default: "",
          parseHTML: (element: HTMLElement) => element.getAttribute(BLOCK_ID_ATTR) || "",
          renderHTML: (attributes: Record<string, unknown>) => ({ [BLOCK_ID_ATTR]: attributes.blockId }),
        },
        data: {
          default: null,
          parseHTML: (element: HTMLElement) => dataFromFallbackElement(element),
          renderHTML: (attributes: Record<string, unknown>) => {
            const data = attributes.data as TDataBlockData | null;
            return data ? { [BLOCK_DATA_ATTR]: JSON.stringify(data) } : {};
          },
        },
      };
    },

    parseHTML() {
      return [{ tag: `div[${DATA_BLOCK_ATTR}]` }];
    },

    renderHTML({ node, HTMLAttributes }) {
      const data = (node.attrs.data as TDataBlockData | null) ?? null;
      const kind = node.attrs.kind as TDataBlockType;
      const fallbackHtml = dataBlockToHtml(data ?? emptyBlockData(kind));
      return [
        "div",
        mergeAttributes(HTMLAttributes, {
          [DATA_BLOCK_ATTR]: "true",
          // A short label so the plain HTML is self-describing to a reader.
          "data-block-label": escapeBlockAttr(kind),
        }),
        // The fallback is rendered raw (parseHTML reads only the attributes, so
        // these children are for readers, not for the editor's model).
        ["div", { class: "data-block-fallback", "data-parsed": "false" }, ...fallbackDom(fallbackHtml)],
      ];
    },

    addNodeView() {
      return ReactNodeViewRenderer((props: NodeViewProps) => {
        const kind = props.node.attrs.kind as TDataBlockType;
        const data = props.node.attrs.data as TDataBlockData | null;
        const renderer = BLOCK_RENDERERS[kind];
        if (renderer) return renderer(props);
        // A kind with no renderer still shows its data rather than vanishing.
        return <FallbackBlockView data={data} />;
      });
    },

    addCommands() {
      return {
        insertDataBlock:
          (props: { kind: TDataBlockType; data?: TDataBlockData; blockId?: string }) =>
          ({ chain, state }) => {
            const node = {
              type: DATA_BLOCK_NODE_NAME,
              attrs: {
                kind: props.kind,
                blockId: props.blockId || newBlockId(),
                data: props.data ?? emptyBlockData(props.kind),
              },
            };
            // A block belongs at document level: inserting it inside a table
            // cell or a list item squeezes it into a sliver of width. Insert
            // after the enclosing top-level block, keep an empty paragraph after
            // it so the cursor has somewhere to go, and never nest.
            const { $from } = state.selection;
            const insertAt = $from.depth > 1 ? $from.after(1) : $from.pos;
            return chain()
              .insertContentAt(insertAt, [node, { type: "paragraph" }])
              .run();
          },
        updateDataBlock:
          (props: { blockId: string; data: TDataBlockData }) =>
          ({ tr, state }) => {
            let found = false;
            state.doc.descendants((node, pos) => {
              if (node.type.name === DATA_BLOCK_NODE_NAME && node.attrs.blockId === props.blockId) {
                tr.setNodeMarkup(pos, undefined, { ...node.attrs, data: props.data });
                found = true;
                return false;
              }
              return true;
            });
            return found;
          },
      };
    },
  });

/**
 * Convert the fallback HTML string into ProseMirror DOM descriptors.
 *
 * This must recurse: the fallback is a real tree (table > thead > tr > th), and
 * copying only the top level's text turns every table into one unreadable run
 * of text in the stored HTML.
 */
const toDomDescriptor = (node: ChildNode): unknown => {
  if (node.nodeType === 3) return node.textContent ?? "";
  const element = node as HTMLElement;
  const attrs: Record<string, string> = {};
  Array.from(element.attributes).forEach((attr) => {
    attrs[attr.name] = attr.value;
  });
  const children = Array.from(element.childNodes).map(toDomDescriptor);
  return [element.tagName.toLowerCase(), attrs, ...children];
};

const fallbackDom = (html: string): unknown[] => {
  if (typeof document === "undefined") return [];
  const template = document.createElement("div");
  template.innerHTML = html;
  return Array.from(template.childNodes).map(toDomDescriptor);
};

const FallbackBlockView = (props: { data: TDataBlockData | null }) => {
  const html = props.data ? dataBlockToHtml(props.data) : "<p>Empty block</p>";
  // NodeViewWrapper is required: tiptap's React renderer refuses a plain element,
  // and an unrenderable node view silently drops the block from the document.
  return (
    <NodeViewWrapper className="data-block my-2" data-block-kind={props.data?.kind ?? "unknown"}>
      <div
        className="rounded-sm border border-subtle p-2 text-caption-sm-regular text-tertiary"
        // The fallback is our own generated HTML (all values escaped).
        dangerouslySetInnerHTML={{ __html: html }}
      />
    </NodeViewWrapper>
  );
};
