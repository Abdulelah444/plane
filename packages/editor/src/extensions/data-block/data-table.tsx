/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useMemo, useState } from "react";
import type { NodeViewProps } from "@tiptap/react";
import { NodeViewWrapper } from "@tiptap/react";
// plane imports
import { Button } from "@makeplane/propel/components/button";
// local imports
import type { TDataBlockCommentHandlers } from "./extension";
import type { TDataTableColumn, TDataTableData, TDataTableRow } from "./types";

type Props = {
  data: TDataTableData;
  editable: boolean;
  onChange: (data: TDataTableData) => void;
  onDelete: () => void;
  /** The block's stable id, set on the wrapper so a thread can be attributed. */
  blockId?: string;
  /** Open comment threads inside this block, for the count badge. */
  threadCount?: number;
  onOpenThreads?: () => void;
};

type TSort = { column: number; direction: "asc" | "desc" } | null;

/**
 * A cell's display text. Unlike the plain-HTML fallback (which prefixes an open
 * marker with "OPEN: "), the live table draws its own amber chip, so it needs
 * just the question.
 */
export const cellDisplayText = (value: TDataTableRow["cells"][number]): string => {
  if (Array.isArray(value)) return value.join("; ");
  if (isOpenMarker(value)) return value.question;
  return String(value ?? "");
};

/** A cell as display text; an open marker renders as an amber OPEN chip. */
export const isOpenMarker = (value: unknown): value is { question: string } =>
  typeof value === "object" && value !== null && "question" in value;

/** Compare two cells for sorting: numbers numerically, everything else A-Z. */
export const compareCells = (a: string, b: string): number => {
  const na = Number(a);
  const nb = Number(b);
  if (a.trim() !== "" && b.trim() !== "" && !Number.isNaN(na) && !Number.isNaN(nb)) return na - nb;
  return a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" });
};

/** Rows in display order for the current sort. */
export const sortRows = (rows: TDataTableRow[], sort: TSort): TDataTableRow[] => {
  if (!sort) return rows;
  const copy = [...rows];
  copy.sort((left, right) => {
    const result = compareCells(
      cellDisplayText(left.cells[sort.column] ?? ""),
      cellDisplayText(right.cells[sort.column] ?? "")
    );
    return sort.direction === "asc" ? result : -result;
  });
  return copy;
};

/**
 * Data table: a real sortable table with a header row, optional row ids
 * (T1, T2…), cells that hold text, lists or refs. Edited row-by-row through a
 * form; the page never scrolls sideways, only the table's own box does.
 */
export const DataTable = (props: Props) => {
  const { data, editable, onChange, onDelete, blockId, threadCount = 0, onOpenThreads } = props;
  const [sort, setSort] = useState<TSort>(null);
  const [editingRow, setEditingRow] = useState<{ index: number; row: TDataTableRow } | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const rows = useMemo(() => sortRows(data.rows, sort), [data.rows, sort]);

  const rowId = (row: TDataTableRow, index: number): string =>
    row.id || (data.rowIdPrefix ? `${data.rowIdPrefix}${index + 1}` : "");

  const toggleSort = (columnIndex: number) => {
    setSort((prev) => {
      if (!prev || prev.column !== columnIndex) return { column: columnIndex, direction: "asc" };
      if (prev.direction === "asc") return { column: columnIndex, direction: "desc" };
      return null;
    });
  };

  const saveRow = (row: TDataTableRow) => {
    if (!editingRow) return;
    const rowsNext = data.rows.map((existing, index) => (index === editingRow.index ? row : existing));
    onChange({ ...data, rows: rowsNext });
    setEditingRow(null);
  };

  const addRow = () => {
    const index = data.rows.length;
    const cells = data.columns.map(() => "");
    const row: TDataTableRow = data.rowIdPrefix ? { id: `${data.rowIdPrefix}${index + 1}`, cells } : { cells };
    setEditingRow({ index, row });
  };

  return (
    <NodeViewWrapper className="data-block data-block-table my-3" data-block-kind="dataTable" data-block-id={blockId}>
      <div className="@container min-w-0 rounded-md border border-subtle">
        <div className="flex flex-wrap items-center gap-2 border-b border-subtle p-2">
          <span className="text-body-sm-medium text-primary">
            {data.title || (data.role === "tasks" ? "Tasks" : "Table")}
          </span>
          <span className="text-caption-sm-regular text-tertiary">
            {data.rows.length} row{data.rows.length === 1 ? "" : "s"}
          </span>
          {threadCount > 0 && (
            <button
              type="button"
              className="grid size-4 place-items-center rounded-full bg-surface-2 text-caption-xs-regular text-tertiary hover:bg-surface-1"
              title={`${threadCount} open comment thread${threadCount === 1 ? "" : "s"}`}
              aria-label={`${threadCount} open comment threads`}
              data-testid="block-thread-count"
              onClick={onOpenThreads}
            >
              {threadCount}
            </button>
          )}
          {sort && (
            <span className="text-caption-sm-regular text-tertiary">
              sorted by {data.columns[sort.column]?.label ?? "column"} ({sort.direction})
            </span>
          )}
          {editable && (
            <span className="ml-auto flex items-center gap-1.5">
              <Button variant="secondary" size="sm" stretch="auto" label="+ Row" onClick={addRow} />
            </span>
          )}
        </div>

        {/* The table scrolls inside its own box; the page never does. */}
        <div className="max-w-full overflow-x-auto">
          <table className="w-full border-collapse text-body-sm-regular">
            <thead>
              <tr>
                {data.rowIdPrefix && (
                  <th className="w-12 border-b border-subtle px-2 py-1 text-left text-tertiary">#</th>
                )}
                {data.columns.map((column, columnIndex) => (
                  <th
                    key={column.key}
                    className="border-b border-subtle px-2 py-1 text-left font-medium text-secondary"
                  >
                    <button
                      type="button"
                      className="flex items-center gap-1 text-left"
                      onClick={() => toggleSort(columnIndex)}
                      aria-label={`Sort by ${column.label}`}
                    >
                      <span>{column.label}</span>
                      <span className="text-tertiary">
                        {sort?.column === columnIndex ? (sort.direction === "asc" ? "↑" : "↓") : "↕"}
                      </span>
                    </button>
                  </th>
                ))}
                {editable && <th className="w-16 border-b border-subtle px-2 py-1" />}
              </tr>
            </thead>
            <tbody>
              {rows.length === 0 ? (
                <tr>
                  <td
                    colSpan={data.columns.length + (data.rowIdPrefix ? 1 : 0) + (editable ? 1 : 0)}
                    className="px-2 py-3 text-caption-sm-regular text-tertiary"
                  >
                    No rows yet.
                  </td>
                </tr>
              ) : (
                rows.map((row) => {
                  const originalIndex = data.rows.indexOf(row);
                  const id = rowId(row, originalIndex);
                  return (
                    <tr key={id || originalIndex} data-row-id={id || undefined} className="align-top">
                      {data.rowIdPrefix && (
                        <td className="font-mono border-b border-subtle px-2 py-1 text-caption-sm-regular whitespace-nowrap text-tertiary">
                          {id}
                        </td>
                      )}
                      {data.columns.map((column, columnIndex) => {
                        const value = row.cells[columnIndex];
                        const open = isOpenMarker(value);
                        return (
                          <td key={column.key} className="min-w-32 border-b border-subtle px-2 py-1 text-primary">
                            {open ? (
                              <span className="inline-flex items-center gap-1 rounded-sm bg-warning-subtle px-1.5 py-0.5 text-caption-sm-regular text-warning-primary">
                                <span className="font-semibold">OPEN</span>
                                <span>{value.question}</span>
                              </span>
                            ) : Array.isArray(value) ? (
                              <span className="flex flex-wrap gap-1">
                                {value.length === 0 ? (
                                  <span className="text-tertiary">—</span>
                                ) : (
                                  value.map((item) => (
                                    <span
                                      key={item}
                                      className="rounded-full bg-layer-2 px-1.5 py-0.5 text-caption-sm-regular"
                                    >
                                      {item}
                                    </span>
                                  ))
                                )}
                              </span>
                            ) : (
                              <span className="break-words">
                                {cellDisplayText(value) || <span className="text-tertiary">—</span>}
                              </span>
                            )}
                          </td>
                        );
                      })}
                      {editable && (
                        <td className="border-b border-subtle px-2 py-1">
                          <button
                            type="button"
                            className="text-caption-sm-regular text-tertiary hover:text-primary"
                            onClick={() => setEditingRow({ index: originalIndex, row })}
                          >
                            Edit
                          </button>
                        </td>
                      )}
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        {editingRow && (
          <RowForm
            row={editingRow.row}
            columns={data.columns}
            isNew={editingRow.index >= data.rows.length}
            onCancel={() => setEditingRow(null)}
            onSave={saveRow}
            onRemove={() => {
              onChange({ ...data, rows: data.rows.filter((_, index) => index !== editingRow.index) });
              setEditingRow(null);
            }}
          />
        )}

        <div className="flex items-center justify-end gap-2 p-1.5">
          {confirmDelete ? (
            <>
              <span className="mr-auto text-caption-sm-regular text-danger-primary">Delete this whole table?</span>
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

type RowFormProps = {
  row: TDataTableRow;
  columns: TDataTableColumn[];
  isNew: boolean;
  onSave: (row: TDataTableRow) => void;
  onCancel: () => void;
  onRemove: () => void;
};

/** Edit one row as a unit: one input per column, plus the row id when used. */
const RowForm = (props: RowFormProps) => {
  const { row, columns, isNew, onSave, onCancel, onRemove } = props;
  const [draft, setDraft] = useState<TDataTableRow>(row);

  const setCell = (index: number, value: string) =>
    setDraft((prev) => ({
      ...prev,
      cells: prev.cells.map((cell, i) => (i === index ? value : cell)),
    }));

  return (
    <div className="flex flex-col gap-2 border-t border-subtle bg-layer-1/60 p-2">
      <span className="text-caption-md-medium text-secondary">{isNew ? "New row" : `Edit ${row.id || "row"}`}</span>
      {row.id !== undefined && (
        <label className="flex w-24 flex-col gap-1">
          <span className="text-caption-sm-regular text-tertiary">Row id</span>
          <input
            className="font-mono h-7 rounded-sm border border-subtle bg-layer-2 px-2 text-caption-sm-regular text-primary outline-none"
            value={draft.id ?? ""}
            onChange={(e) => setDraft({ ...draft, id: e.target.value })}
          />
        </label>
      )}
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        {columns.map((column, index) => (
          <label key={column.key} className="flex min-w-0 flex-col gap-1">
            <span className="text-caption-sm-regular text-tertiary">{column.label}</span>
            <textarea
              className="min-h-14 w-full rounded-sm border border-subtle bg-layer-2 p-1.5 text-caption-sm-regular text-primary outline-none"
              value={cellDisplayText(draft.cells[index] ?? "")}
              onChange={(e) => setCell(index, e.target.value)}
            />
          </label>
        ))}
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        <Button variant="primary" size="sm" stretch="auto" label="Save row" onClick={() => onSave(draft)} />
        <Button variant="secondary" size="sm" stretch="auto" label="Cancel" onClick={onCancel} />
        {!isNew && (
          <button
            type="button"
            className="ml-auto rounded-sm px-1.5 py-0.5 text-caption-sm-regular text-danger-primary"
            onClick={onRemove}
          >
            Remove row
          </button>
        )}
      </div>
    </div>
  );
};

/** The tiptap node view for a data table. */
export const DataTableBlockView = (props: NodeViewProps) => {
  const data = (props.node.attrs.data as TDataTableData | null) ?? {
    kind: "dataTable",
    columns: [],
    rows: [],
  };
  const blockId = (props.node.attrs.blockId as string) || "";
  const handlers = (props.extension.storage as { handlers?: TDataBlockCommentHandlers } | undefined)?.handlers;
  const threadCount = handlers?.getThreadCount?.(blockId) ?? 0;
  return (
    <DataTable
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
