/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useState } from "react";
import type { NodeViewProps } from "@tiptap/react";
import { NodeViewWrapper } from "@tiptap/react";
// plane imports
import { Button } from "@makeplane/propel/components/button";
// local imports
import type { TDataBlockCommentHandlers } from "./extension";
import { MermaidDiagramView } from "./mermaid-view";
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

/**
 * Mermaid block: a definition drawn as SVG in the host page.
 *
 * The drawing itself is `MermaidDiagramView`, the renderer every surface shares
 * with the copilot chat; this wrapper only adds what belongs to an editor node —
 * the header, the source editor, delete, and the comment badge. A definition
 * that does not parse shows its source and the parse error, never a blank box.
 */
export const MermaidDiagram = (props: Props) => {
  const { data, editable, onChange, onDelete, blockId, threadCount = 0, onOpenThreads } = props;
  const [viewSource, setViewSource] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [draft, setDraft] = useState(data.diagram ?? "");

  // Keep the editor's copy of the draft in step when the block changes underneath.
  useEffect(() => {
    setDraft(data.diagram ?? "");
  }, [data.diagram]);

  return (
    <NodeViewWrapper className="data-block data-block-mermaid my-3" data-block-kind="mermaid" data-block-id={blockId}>
      <div className="min-w-0 rounded-md border border-subtle">
        <div className="flex flex-wrap items-center gap-2 border-b border-subtle p-2">
          <span className="text-body-sm-medium text-primary">Mermaid diagram</span>
          {data.caption && <span className="text-caption-sm-regular text-tertiary">{data.caption}</span>}
          {threadCount > 0 && onOpenThreads && (
            <button
              type="button"
              className="rounded-full bg-accent-subtle px-1.5 py-0.5 text-caption-sm-regular text-accent-primary"
              onClick={onOpenThreads}
            >
              {threadCount} {threadCount === 1 ? "comment" : "comments"}
            </button>
          )}
        </div>

        <div className="p-2">
          <MermaidDiagramView
            diagram={data.diagram}
            editable={editable}
            viewSource={viewSource}
            onViewSourceChange={setViewSource}
            sourceEditor={
              <div className="flex flex-col gap-1.5">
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
            }
          />
        </div>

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
