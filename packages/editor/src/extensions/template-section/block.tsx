/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useSyncExternalStore } from "react";
import type { NodeViewProps } from "@tiptap/react";
import { NodeViewContent, NodeViewWrapper } from "@tiptap/react";
// plane imports
import { ChevronDownOutline, ChevronRightOutline, CloseOutline, RefreshOutline } from "@makeplane/propel/icons";
import { cn } from "@plane/utils";
// local imports
import { ETemplateSectionStatus, type TTemplateSectionStorage } from "./types";

type Props = NodeViewProps;

const STATUS_DOT: Record<string, string> = {
  [ETemplateSectionStatus.EMPTY]: "bg-tertiary",
  [ETemplateSectionStatus.GENERATING]: "bg-accent-primary animate-pulse",
  [ETemplateSectionStatus.FILLED]: "bg-success",
  [ETemplateSectionStatus.FAILED]: "bg-danger-primary",
  [ETemplateSectionStatus.EDITED]: "bg-warning",
};

/**
 * Node view for a template section. Quiet look: a thin left rule and a small
 * header (collapse, status dot, menu), no heavy boxes. Prompts never appear.
 */
export function TemplateSectionBlock(props: Props) {
  const { editor, node, getPos, deleteNode, selected, extension } = props;
  const attrs = node.attrs as Record<string, string>;
  const templateId = attrs["data-template-id"] || "";
  const sectionId = attrs["data-section-id"] || "";
  const status = attrs["data-status"] || ETemplateSectionStatus.EMPTY;

  const storage = extension.storage as TTemplateSectionStorage;
  const { collapseState, handlers } = storage;

  // Per-user, local only; never persisted, but shared across sections so the
  // floating "Collapse all" / "Expand all" control can drive them together.
  const collapsed = useSyncExternalStore(collapseState.subscribe, () => collapseState.isCollapsed(sectionId));

  useEffect(() => {
    collapseState.register(sectionId);
    return () => collapseState.unregister(sectionId);
  }, [collapseState, sectionId]);

  const heading = node.firstChild?.textContent?.trim() || sectionId || "Section";
  const placeholder = handlers?.getPlaceholder?.({ templateId, sectionId }) || "Empty";
  const threadCount = handlers?.getThreadCount?.({ sectionId }) ?? 0;

  // The body is everything after the heading (first child).
  const isBodyEmpty = node.childCount <= 1 || (node.childCount === 2 && node.lastChild?.childCount === 0);

  const clearBody = () => {
    const pos = getPos();
    if (typeof pos !== "number") return;
    // Keep the heading (child 0); replace the rest with one empty paragraph.
    const from = pos + 1 + (node.firstChild?.nodeSize ?? 0);
    const to = pos + node.nodeSize - 1;
    editor.chain().focus().insertContentAt({ from, to }, { type: "paragraph" }).run();
  };

  return (
    <NodeViewWrapper
      className={cn("template-section group/section relative my-1 border-l-2 pl-3", selected && "border-accent-strong")}
    >
      {/* Header */}
      <div className="flex items-center gap-1.5">
        <button
          type="button"
          className="shrink-0 rounded-sm p-0.5 text-tertiary hover:text-primary"
          onClick={() => collapseState.toggle(sectionId)}
          aria-label={collapsed ? "Expand section" : "Collapse section"}
        >
          {collapsed ? <ChevronRightOutline className="size-3.5" /> : <ChevronDownOutline className="size-3.5" />}
        </button>
        <span
          className={cn(
            "size-1.5 shrink-0 rounded-full",
            STATUS_DOT[status] || STATUS_DOT[ETemplateSectionStatus.EMPTY]
          )}
        />
        {collapsed && <span className="min-w-0 truncate text-body-sm-medium text-primary">{heading}</span>}

        {threadCount > 0 && (
          <button
            type="button"
            className="grid size-4 place-items-center rounded-full bg-surface-2 text-caption-xs-regular text-tertiary hover:bg-surface-1"
            title={`${threadCount} open comment thread${threadCount === 1 ? "" : "s"}`}
            aria-label={`${threadCount} open comment threads`}
            data-testid="section-thread-count"
            onClick={() => handlers?.onOpenThreads?.({ sectionId })}
          >
            {threadCount}
          </button>
        )}

        <span className="ml-auto flex shrink-0 items-center gap-0.5 opacity-0 transition-opacity group-hover/section:opacity-100 focus-within:opacity-100">
          <button
            type="button"
            className="flex items-center gap-1 rounded-sm px-1.5 py-0.5 text-caption-sm-regular text-tertiary hover:text-primary"
            onClick={() => handlers?.onRegenerateSection?.({ templateId, sectionId })}
            title="Regenerate this section"
          >
            <RefreshOutline className="size-3" />
            Regenerate
          </button>
          <button
            type="button"
            className="rounded-sm px-1.5 py-0.5 text-caption-sm-regular text-tertiary hover:text-primary"
            onClick={() => {
              // Clear is a person's judgement: confirm before emptying the body.
              if (window.confirm("Clear this section's content?")) clearBody();
            }}
            title="Clear section body"
          >
            Clear
          </button>
          {editor.isEditable && (
            <button
              type="button"
              className="grid size-6 place-items-center rounded-sm text-tertiary hover:text-danger-primary"
              onClick={deleteNode}
              title="Remove section"
              aria-label="Remove section"
            >
              <CloseOutline className="size-3.5" />
            </button>
          )}
        </span>
      </div>

      {/* Body */}
      {!collapsed && (
        <div className="relative">
          <NodeViewContent className="min-h-6" />
          {isBodyEmpty && (
            <span className="pointer-events-none absolute top-7 left-0 text-caption-sm-regular text-tertiary">
              {placeholder}
            </span>
          )}
        </div>
      )}
    </NodeViewWrapper>
  );
}
