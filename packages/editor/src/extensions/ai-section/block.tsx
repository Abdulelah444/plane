/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { NodeViewProps } from "@tiptap/react";
import { NodeViewContent, NodeViewWrapper } from "@tiptap/react";
// plane imports
import { RefreshOutline } from "@makeplane/propel/icons";
import { cn } from "@plane/utils";
// local imports
import type { AISectionExtensionStorage } from "./extension";
import { ESectionAttributeNames, ESectionStatus } from "./types";
import type { TSectionBlockAttributes } from "./types";

export type TAISectionBlockProps = NodeViewProps & {
  node: NodeViewProps["node"] & { attrs: TSectionBlockAttributes };
};

/**
 * Renders a generated section.
 *
 * The content is editable — a user must be able to fix a generated paragraph —
 * but the block's identity (which section it is) is not, so the template key
 * survives edits and a later regenerate replaces this block's body only.
 */
export function AISectionBlock(props: TAISectionBlockProps) {
  const { editor, node, deleteNode, extension } = props;
  const attrs = node.attrs;
  const sectionKey = attrs[ESectionAttributeNames.KEY];
  const name = attrs[ESectionAttributeNames.NAME];
  const storedVersion = attrs[ESectionAttributeNames.VERSION];
  const status = attrs[ESectionAttributeNames.STATUS];

  // The host app supplies the current template version and the refresh
  // handler through ``aiHandler``; the editor package stays free of fetching.
  const storage = extension.storage as AISectionExtensionStorage;

  const currentVersion = storage?.currentSectionVersion?.(sectionKey);
  const isStale = Boolean(currentVersion && storedVersion && currentVersion !== storedVersion);
  const isFailed = status === ESectionStatus.FAILED;
  // The Refresh control is only meaningful when the host supplies a handler;
  // without one it is a dead control, so it is hidden.
  const canRefresh = Boolean(storage?.onRefreshSection);

  return (
    <NodeViewWrapper
      data-section-key={sectionKey}
      data-section-status={isStale ? ESectionStatus.STALE : status}
      className={cn(
        "editor-ai-section group/section relative my-3 rounded-md border transition-colors",
        isFailed
          ? "border-danger-subtle bg-danger-subtle/30"
          : isStale
            ? "border-warning-subtle bg-warning-subtle/20"
            : "border-subtle bg-layer-1/40"
      )}
    >
      <div className="flex items-center justify-between gap-2 border-b border-subtle/60 px-3 py-1.5">
        <div className="flex min-w-0 items-center gap-2">
          <span className="truncate text-caption-md-medium text-secondary">{name || sectionKey}</span>
          {isFailed && (
            <span className="shrink-0 rounded-full bg-danger-subtle px-2 py-0.5 text-caption-sm-regular text-danger-primary">
              Failed
            </span>
          )}
          {isStale && !isFailed && (
            <span className="shrink-0 rounded-full bg-warning-subtle px-2 py-0.5 text-caption-sm-regular text-warning-primary">
              Prompt changed
            </span>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1 opacity-0 transition-opacity group-hover/section:opacity-100 focus-within:opacity-100">
          {canRefresh && isStale && (
            <button
              type="button"
              className="rounded-sm px-2 py-0.5 text-caption-sm-regular text-warning-primary hover:bg-layer-2"
              onClick={() => storage?.onRefreshSection?.(sectionKey)}
              title="Regenerate this section with the updated prompt"
            >
              Refresh
            </button>
          )}
          {canRefresh && (
            <button
              type="button"
              className="grid size-6 place-items-center rounded-sm text-tertiary hover:bg-layer-2"
              onClick={() => storage?.onRefreshSection?.(sectionKey)}
              title="Regenerate this section"
              aria-label={`Regenerate ${name || sectionKey}`}
            >
              <RefreshOutline className="size-3.5" />
            </button>
          )}
          {editor.isEditable && (
            <button
              type="button"
              className="rounded-sm px-2 py-0.5 text-caption-sm-regular text-tertiary hover:bg-layer-2 hover:text-danger-primary"
              onClick={() => deleteNode()}
              title="Remove this section"
            >
              Remove
            </button>
          )}
        </div>
      </div>

      <NodeViewContent as="div" className="px-3 py-2" />
    </NodeViewWrapper>
  );
}
