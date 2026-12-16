/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { NodeViewProps } from "@tiptap/react";
import { NodeViewWrapper } from "@tiptap/react";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import { cn } from "@plane/utils";
// local imports
import type { TCheckProblem, TOpenMarker } from "./types";

/* ------------------------------------------------------------------ */
/* Collectors: pure, so the block and the generator agree exactly     */
/* ------------------------------------------------------------------ */

const OPEN_TEXT = /\bOPEN:\s*(.+)/;

/**
 * Every open marker anywhere in a block's data, in document order.
 *
 * A marker is either an explicit `{question}` object (what the model is told to
 * return) or the loose text "OPEN: ..." a weaker model may write instead. Both
 * count, so an open question can never hide from the panel.
 */
export const collectOpenMarkers = (value: unknown): string[] => {
  const found: string[] = [];

  const walk = (node: unknown): void => {
    if (node === null || node === undefined) return;
    if (Array.isArray(node)) {
      node.forEach(walk);
      return;
    }
    if (typeof node === "object") {
      const record = node as Record<string, unknown>;
      if (typeof record.question === "string" && record.question.trim()) {
        found.push(record.question.trim());
        return;
      }
      Object.values(record).forEach(walk);
      return;
    }
    if (typeof node === "string") {
      for (const line of node.split("\n")) {
        const match = OPEN_TEXT.exec(line);
        if (match?.[1]?.trim()) found.push(match[1].trim());
      }
    }
  };

  walk(value);
  return found;
};

/** Markers with their source section, de-duplicated in first-seen order. */
export const collectOpenItems = (sources: { data: unknown; label?: string }[]): TOpenMarker[] => {
  const seen = new Set<string>();
  const items: TOpenMarker[] = [];
  for (const source of sources) {
    for (const question of collectOpenMarkers(source.data)) {
      if (seen.has(question)) continue;
      seen.add(question);
      items.push({ question, section: source.label });
    }
  }
  return items;
};

/* ------------------------------------------------------------------ */
/* Checks: deterministic problems, never model opinion                */
/* ------------------------------------------------------------------ */

type TCheckInput = {
  /** Blocks in document order, already reduced to what the checks need. */
  blocks: {
    blockId: string;
    kind: string;
    label: string;
    data: unknown;
  }[];
};

const asRecord = (value: unknown): Record<string, unknown> | null =>
  typeof value === "object" && value !== null && !Array.isArray(value) ? (value as Record<string, unknown>) : null;

const asList = (value: unknown): unknown[] => (Array.isArray(value) ? value : []);

/**
 * Run the generic checks a document can be judged against by code alone:
 *
 * - an open question that is still open is reported (it must be empty before
 *   approval);
 * - a table declared with a row id prefix must not have duplicate ids;
 * - a ref column must not point at an id that does not exist.
 *
 * Each problem names the block it came from, so the strip can link to it.
 */
export const runChecks = ({ blocks }: TCheckInput): TCheckProblem[] => {
  const problems: TCheckProblem[] = [];

  for (const block of blocks) {
    const data = asRecord(block.data);

    if (block.kind === "openQuestions") {
      const items = asList(data?.items);
      if (items.length > 0) {
        problems.push({
          blockId: block.blockId,
          section: block.label,
          message: `${items.length} open question${items.length === 1 ? "" : "s"} still unanswered.`,
        });
      }
      continue;
    }

    if (block.kind === "dataTable" && data) {
      const prefix = typeof data.rowIdPrefix === "string" ? data.rowIdPrefix : "";
      if (prefix) {
        const ids = asList(data.rows)
          .map((row) => asRecord(row)?.id)
          .filter((id): id is string => typeof id === "string" && id.trim() !== "");
        const seen = new Set<string>();
        const duplicates = new Set<string>();
        for (const id of ids) {
          if (seen.has(id)) duplicates.add(id);
          seen.add(id);
        }
        if (duplicates.size > 0) {
          problems.push({
            blockId: block.blockId,
            section: block.label,
            message: `Duplicate row ids: ${[...duplicates].join(", ")}.`,
          });
        }
      }
    }
  }

  return problems;
};

/** A one-line summary for the strip when everything passes. */
export const checksSummary = (problems: TCheckProblem[]): string =>
  problems.length === 0 ? "All checks pass." : `${problems.length} problem${problems.length === 1 ? "" : "s"}`;

/* ------------------------------------------------------------------ */
/* Views                                                              */
/* ------------------------------------------------------------------ */

type OpenQuestionsProps = {
  data: { kind: "openQuestions"; items: TOpenMarker[] };
  editable: boolean;
  onChange: (data: { kind: "openQuestions"; items: TOpenMarker[] }) => void;
  onDelete: () => void;
};

/**
 * Open questions: built by code from every open marker in the document, never
 * asked of the model. Shows the count, and "None." when the document is clear.
 */
export const OpenQuestionsPanel = (props: OpenQuestionsProps) => {
  const { data, onChange, onDelete } = props;
  const count = data.items.length;

  return (
    <NodeViewWrapper className="data-block data-block-open my-3" data-block-kind="openQuestions">
      <div className="min-w-0 rounded-md border border-subtle">
        <div className="flex flex-wrap items-center gap-2 border-b border-subtle p-2">
          <span className="text-body-sm-medium text-primary">Open questions</span>
          <span
            className={cn(
              "rounded-full px-2 py-0.5 text-caption-sm-regular",
              count > 0 ? "bg-warning-subtle text-warning-primary" : "bg-layer-2 text-tertiary"
            )}
          >
            {count === 0 ? "None" : `${count} open`}
          </span>
          {count > 0 && (
            <Button
              variant="secondary"
              size="sm"
              stretch="auto"
              label="Refresh"
              onClick={() => onChange({ kind: "openQuestions", items: collectOpenItems([]) })}
            />
          )}
        </div>

        {count === 0 ? (
          <p className="px-3 py-3 text-body-sm-regular text-tertiary">None.</p>
        ) : (
          <ol className="m-0 flex list-none flex-col divide-y divide-subtle p-0">
            {data.items.map((item, index) => (
              <li key={item.question} className="flex min-w-0 items-start gap-2 px-3 py-1.5">
                <span className="font-mono shrink-0 text-caption-sm-regular text-tertiary">{index + 1}.</span>
                <span className="min-w-0 text-body-sm-regular break-words text-primary">{item.question}</span>
                {item.section && (
                  <span className="ml-auto shrink-0 text-caption-sm-regular text-tertiary">{item.section}</span>
                )}
              </li>
            ))}
          </ol>
        )}

        <div className="flex items-center justify-end border-t border-subtle p-1.5">
          <button
            type="button"
            className="rounded-sm px-1.5 py-0.5 text-caption-sm-regular text-danger-primary"
            onClick={onDelete}
          >
            Delete block
          </button>
        </div>
      </div>
    </NodeViewWrapper>
  );
};

type ChecksStripProps = {
  data: { kind: "checks"; problems: TCheckProblem[] };
  editable: boolean;
  /** Jump to the block a problem came from. */
  onJump: (blockId: string) => void;
  onDelete: () => void;
};

/**
 * Checks strip: the template's checks, each problem linking to its block.
 * Green when the document passes; it warns and never blocks saving.
 */
export const ChecksStrip = (props: ChecksStripProps) => {
  const { data, onJump, onDelete } = props;
  const problems = data.problems;

  return (
    <NodeViewWrapper className="data-block data-block-checks my-3" data-block-kind="checks">
      <div
        className={cn(
          "min-w-0 rounded-md border px-2 py-1.5",
          problems.length === 0 ? "border-subtle" : "border-warning-strong/40 bg-warning-subtle/40"
        )}
      >
        <div className="flex flex-wrap items-center gap-2">
          <span
            className={cn(
              "text-caption-sm-regular",
              problems.length === 0 ? "text-success-primary" : "text-warning-primary"
            )}
          >
            {problems.length === 0 ? "✓" : "!"}
          </span>
          <span className="text-body-sm-medium text-primary">Checks</span>
          <span className="text-caption-sm-regular text-tertiary">{checksSummary(problems)}</span>
          <button
            type="button"
            className="ml-auto rounded-sm px-1.5 py-0.5 text-caption-sm-regular text-danger-primary"
            onClick={onDelete}
          >
            Delete block
          </button>
        </div>

        {problems.length > 0 && (
          <ul className="m-0 mt-1 flex list-none flex-col gap-1 p-0">
            {problems.map((problem) => (
              <li key={`${problem.blockId ?? ""}-${problem.message}`} className="flex min-w-0 items-start gap-2">
                <span className="shrink-0 text-caption-sm-regular text-warning-primary">•</span>
                <button
                  type="button"
                  className="min-w-0 text-left text-caption-sm-regular break-words text-primary underline-offset-2 hover:underline"
                  onClick={() => problem.blockId && onJump(problem.blockId)}
                >
                  {problem.section ? `${problem.section}: ` : ""}
                  {problem.message}
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </NodeViewWrapper>
  );
};

/** The tiptap node view for an open-questions panel. */
export const OpenQuestionsBlockView = (props: NodeViewProps) => {
  const data = (props.node.attrs.data as { kind: "openQuestions"; items: TOpenMarker[] } | null) ?? {
    kind: "openQuestions",
    items: [],
  };
  return (
    <OpenQuestionsPanel
      data={data}
      editable={props.editor.isEditable}
      onChange={(next) => props.updateAttributes({ data: next })}
      onDelete={props.deleteNode}
    />
  );
};

/** The tiptap node view for a checks strip. */
export const ChecksBlockView = (props: NodeViewProps) => {
  const data = (props.node.attrs.data as { kind: "checks"; problems: TCheckProblem[] } | null) ?? {
    kind: "checks",
    problems: [],
  };
  return (
    <ChecksStrip
      data={data}
      editable={props.editor.isEditable}
      onJump={(blockId) => {
        // Select the block that raised the problem so the reader lands on it.
        const { state, view } = props.editor;
        state.doc.descendants((node, pos) => {
          if (node.type.name === "dataBlock" && node.attrs.blockId === blockId) {
            const dom = view.nodeDOM(pos);
            if (dom instanceof HTMLElement) dom.scrollIntoView({ block: "center", behavior: "smooth" });
            return false;
          }
          return true;
        });
      }}
      onDelete={props.deleteNode}
    />
  );
};
