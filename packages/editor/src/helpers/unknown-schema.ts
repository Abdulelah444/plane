/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Tolerating nodes and marks the editor does not know.
 *
 * A collaborative body can carry a node or mark written by a newer client, or
 * left over from an extension this build does not include. Left alone, y-tiptap
 * tries `schema.node(name, ...)` / `schema.mark(name, ...)`, throws, and then
 * *deletes* the Y element (or the whole Y text) as a "concurrent action" bug —
 * silently destroying the rest of the paragraph.
 *
 * Instead we scan the Y document before the editor is built, and for every name
 * the schema lacks we register a neutral placeholder: an atom node (or a mark)
 * named exactly like the unknown one, rendering a small generic placeholder.
 * The document keeps everything around it, nothing is deleted, and nothing throws.
 */

import { Mark, Node } from "@tiptap/core";
import type { Extensions } from "@tiptap/core";
import type { Schema } from "@tiptap/pm/model";
import * as Y from "yjs";

/** Wrapper for keys y-tiptap itself puts on text deltas (never user marks). */
const RESERVED_Y_ATTRIBUTES = new Set(["ychange"]);

/** Mark names in y-tiptap can carry a `--<hash>` suffix; strip it for the schema name. */
const HASHED_MARK_NAME = /(.*)(--[a-zA-Z0-9+/=]{8})$/;
function markNameOf(attributeKey: string): string {
  return HASHED_MARK_NAME.exec(attributeKey)?.[1] ?? attributeKey;
}

export type TUnknownSchemaNames = {
  nodes: string[];
  marks: string[];
};

/** Every node name (with whether it sits inline) and mark name present in a Y fragment. */
export function collectDocumentNames(fragment: Y.XmlFragment | null | undefined): TUnknownSchemaNames & {
  inlineNodes: Set<string>;
} {
  const nodes = new Set<string>();
  const inlineNodes = new Set<string>();
  const marks = new Set<string>();
  if (!fragment) return { nodes: [], marks: [], inlineNodes };

  // Parent names that hold inline content; an unknown child of one must be inline.
  const INLINE_PARENTS = new Set(["paragraph", "heading"]);

  const visit = (type: unknown, parentName: string | null) => {
    if (type instanceof Y.XmlElement) {
      nodes.add(type.nodeName);
      if (parentName && INLINE_PARENTS.has(parentName)) inlineNodes.add(type.nodeName);
      type.toArray().forEach((child) => visit(child, type.nodeName));
    } else if (type instanceof Y.XmlText) {
      // `toDelta()` without a snapshot carries no `ychange` attributes.
      for (const op of type.toDelta() as Array<{ attributes?: Record<string, unknown> }>) {
        for (const key of Object.keys(op.attributes ?? {})) {
          if (RESERVED_Y_ATTRIBUTES.has(key)) continue;
          marks.add(markNameOf(key));
        }
      }
    }
  };

  fragment.toArray().forEach((child) => visit(child, null));
  return { nodes: Array.from(nodes), marks: Array.from(marks), inlineNodes };
}

/** Names in the document that the schema does not know. */
export function unknownSchemaNames(
  document: Y.Doc | null | undefined,
  schema: Schema,
  field = "default"
): TUnknownSchemaNames {
  const present = collectDocumentNames(document?.getXmlFragment(field));
  return {
    nodes: present.nodes.filter((name) => !schema.nodes[name]),
    marks: present.marks.filter((name) => !schema.marks[name]),
  };
}

/**
 * Placeholder extensions for the unknown node/mark names in a Y document.
 *
 * Returns `[]` when the document holds only names the schema knows. The
 * extensions are named exactly like the unknown Y names so y-tiptap resolves
 * them instead of deleting the content.
 */
export function unknownSchemaExtensions(
  document: Y.Doc | null | undefined,
  schema: Schema,
  field = "default"
): Extensions {
  const fragment = document?.getXmlFragment(field);
  const present = collectDocumentNames(fragment);
  const unknownNodes = present.nodes.filter((name) => !schema.nodes[name]);
  const unknownMarks = present.marks.filter((name) => !schema.marks[name]);

  const extensions: Extensions = [];
  for (const name of unknownNodes) {
    extensions.push(createPlaceholderNode(name, present.inlineNodes.has(name)));
  }
  for (const name of unknownMarks) {
    extensions.push(createPlaceholderMark(name));
  }
  return extensions;
}

/**
 * A neutral atom placeholder for an unknown node. `atom: true` and no content
 * keep its position in the document without guessing at inner structure, so the
 * rest of the body (before and after) parses and renders untouched.
 */
function createPlaceholderNode(name: string, inline: boolean) {
  return Node.create({
    name,
    inline,
    group: inline ? "inline" : "block",
    atom: true,
    selectable: false,
    draggable: false,
    parseHTML() {
      return [{ tag: `span[data-unknown-node="${name}"], div[data-unknown-node="${name}"]` }];
    },
    renderHTML() {
      return [
        "span",
        {
          "data-unknown-node": name,
          class:
            "unknown-node-placeholder rounded-sm border border-dashed border-subtle px-2 py-1 text-caption-sm-regular text-tertiary",
          contenteditable: "false",
        },
        "Unknown block",
      ];
    },
  });
}

/** A neutral placeholder mark for an unknown mark (keeps text, adds no styling). */
function createPlaceholderMark(name: string) {
  return Mark.create({
    name,
    excludes: "",
    inclusive: false,
    parseHTML() {
      return [{ tag: `span[data-unknown-mark="${name}"]` }];
    },
    renderHTML({ HTMLAttributes }) {
      return ["span", { ...HTMLAttributes, "data-unknown-mark": name }, 0];
    },
  });
}
