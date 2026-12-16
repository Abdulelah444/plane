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
import { cn } from "@plane/utils";
// local imports
import type { TCoveragePayload } from "./types";

type Props = {
  data: { kind: "coverage" } & TCoveragePayload;
  editable: boolean;
  onChange: (data: { kind: "coverage" } & TCoveragePayload) => void;
  onDelete: () => void;
};

export const cellKey = (rowIndex: number, columnIndex: number): string => `${rowIndex}:${columnIndex}`;

export const isFilled = (filled: string[], rowIndex: number, columnIndex: number): boolean =>
  filled.includes(cellKey(rowIndex, columnIndex));

/** Every gap, derived from what is filled (never stored twice, so it cannot drift). */
export const computeGaps = (rows: string[], columns: string[], filled: string[]): { row: string; column: string }[] => {
  const gaps: { row: string; column: string }[] = [];
  rows.forEach((row, rowIndex) => {
    columns.forEach((column, columnIndex) => {
      if (!isFilled(filled, rowIndex, columnIndex)) gaps.push({ row, column });
    });
  });
  return gaps;
};

/**
 * Build a coverage payload from two source lists: rows (for example requests)
 * and columns (for example tests), with each filled cell named by a reference.
 */
export const buildCoverage = (args: {
  rowsLabel: string;
  columnsLabel: string;
  rows: string[];
  columns: string[];
  pairs: [string, string][];
}): { kind: "coverage" } & TCoveragePayload => {
  const rowIndexes = new Map(args.rows.map((row, index) => [row, index]));
  const columnIndexes = new Map(args.columns.map((column, index) => [column, index]));
  const filled: string[] = [];
  for (const [row, column] of args.pairs) {
    const rowIndex = rowIndexes.get(row);
    const columnIndex = columnIndexes.get(column);
    if (rowIndex === undefined || columnIndex === undefined) continue;
    const key = cellKey(rowIndex, columnIndex);
    if (!filled.includes(key)) filled.push(key);
  }
  return {
    kind: "coverage",
    rowsLabel: args.rowsLabel,
    columnsLabel: args.columnsLabel,
    rows: args.rows,
    columns: args.columns,
    filled,
    gaps: computeGaps(args.rows, args.columns, filled),
  };
};

/**
 * Coverage grid: rows from one block against columns from another, filled from
 * references, with gaps called out. Toggling a cell is the edit; the gaps list
 * is always recomputed so it can never disagree with the cells.
 */
export const CoverageGrid = (props: Props) => {
  const { data, editable, onChange, onDelete } = props;
  const [confirmDelete, setConfirmDelete] = useState(false);

  const byRow = useMemo(() => {
    return data.rows.map((row, rowIndex) => ({
      row,
      cells: data.columns.map((column, columnIndex) => ({
        column,
        columnIndex,
        filled: isFilled(data.filled, rowIndex, columnIndex),
      })),
    }));
  }, [data.rows, data.columns, data.filled]);

  const gapCount = data.rows.length * data.columns.length - data.filled.length;

  const toggle = (rowIndex: number, columnIndex: number) => {
    if (!editable) return;
    const key = cellKey(rowIndex, columnIndex);
    const filled = isFilled(data.filled, rowIndex, columnIndex)
      ? data.filled.filter((entry) => entry !== key)
      : [...data.filled, key];
    onChange({ ...data, filled, gaps: computeGaps(data.rows, data.columns, filled) });
  };

  if (data.rows.length === 0 || data.columns.length === 0) {
    return (
      <NodeViewWrapper className="data-block data-block-coverage my-3" data-block-kind="coverage">
        <div className="rounded-md border border-subtle p-2 text-caption-sm-regular text-tertiary">
          Coverage needs at least one row and one column. It is filled from a template&apos;s references.
        </div>
      </NodeViewWrapper>
    );
  }

  return (
    <NodeViewWrapper className="data-block data-block-coverage my-3" data-block-kind="coverage">
      <div className="min-w-0 rounded-md border border-subtle">
        <div className="flex flex-wrap items-center gap-2 border-b border-subtle p-2">
          <span className="text-body-sm-medium text-primary">Coverage</span>
          <span className="text-caption-sm-regular text-tertiary">
            {data.rowsLabel} × {data.columnsLabel}
          </span>
          <span
            className={cn(
              "rounded-full px-2 py-0.5 text-caption-sm-regular",
              gapCount > 0 ? "bg-warning-subtle text-warning-primary" : "bg-layer-2 text-tertiary"
            )}
          >
            {gapCount === 0 ? "No gaps" : `${gapCount} gap${gapCount === 1 ? "" : "s"}`}
          </span>
        </div>

        <div className="max-w-full overflow-x-auto">
          <table className="border-collapse text-caption-sm-regular">
            <thead>
              <tr>
                <th className="border-b border-subtle px-2 py-1 text-left text-tertiary">{data.rowsLabel}</th>
                {data.columns.map((column) => (
                  <th key={column} className="border-b border-subtle px-2 py-1 text-left font-medium text-secondary">
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {byRow.map((entry, rowIndex) => (
                <tr key={entry.row}>
                  <td className="font-mono border-b border-subtle px-2 py-1 whitespace-nowrap text-tertiary">
                    {entry.row}
                  </td>
                  {entry.cells.map((cell) => (
                    <td key={cell.column} className="border-b border-subtle p-0 text-center">
                      <button
                        type="button"
                        className={cn(
                          "grid size-8 place-items-center",
                          cell.filled ? "text-success-primary" : "bg-warning-subtle/40 text-warning-primary"
                        )}
                        onClick={() => toggle(rowIndex, cell.columnIndex)}
                        disabled={!editable}
                        aria-label={`${entry.row} against ${cell.column}: ${cell.filled ? "covered" : "gap"}`}
                      >
                        {cell.filled ? "✓" : "–"}
                      </button>
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {gapCount > 0 && (
          <ul className="m-0 flex list-none flex-wrap gap-x-3 gap-y-1 border-t border-subtle p-2">
            {computeGaps(data.rows, data.columns, data.filled).map((gap) => (
              <li key={`${gap.row}-${gap.column}`} className="text-caption-sm-regular text-warning-primary">
                {gap.row} has no {gap.column}
              </li>
            ))}
          </ul>
        )}

        <div className="flex items-center justify-end gap-2 p-1.5">
          {confirmDelete ? (
            <>
              <span className="mr-auto text-caption-sm-regular text-danger-primary">Delete this coverage grid?</span>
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

/** The tiptap node view for a coverage grid. */
export const CoverageBlockView = (props: NodeViewProps) => {
  const data = (props.node.attrs.data as ({ kind: "coverage" } & TCoveragePayload) | null) ?? {
    kind: "coverage",
    rowsLabel: "Rows",
    columnsLabel: "Columns",
    rows: [],
    columns: [],
    filled: [],
    gaps: [],
  };
  return (
    <CoverageGrid
      data={data}
      editable={props.editor.isEditable}
      onChange={(next) => props.updateAttributes({ data: next })}
      onDelete={props.deleteNode}
    />
  );
};
