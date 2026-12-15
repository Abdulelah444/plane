/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useMemo, useRef, useState } from "react";
import { observer } from "mobx-react";
import Papa from "papaparse";
import { useVirtualizer } from "@tanstack/react-virtual";
// plane imports
import { SearchOutline } from "@makeplane/propel/icons";
import { VaultService } from "@plane/services";
import type { TVaultFile } from "@plane/types";

const vaultService = new VaultService();

const ROW_HEIGHT = 34;
const MAX_PREVIEW_ROWS = 5000;
const FIVE_MB = 5 * 1024 * 1024;
const ROW_NUM_WIDTH = 56;

type Props = {
  file: TVaultFile;
  workspaceSlug: string;
  projectId: string;
  content: string;
};

const isNumeric = (value: string) => /^-?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?$/i.test(value.trim());

export const CsvPreview = observer(function CsvPreview(props: Props) {
  const { file, workspaceSlug, projectId, content } = props;
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<{ key: number; dir: "asc" | "desc" } | null>(null);
  const scrollRef = useRef<HTMLDivElement | null>(null);

  const truncated = file.size > FIVE_MB;

  const { header, rows, numCols } = useMemo(() => {
    const parsed = Papa.parse<string[]>(content.replace(/^\uFEFF/, ""), { skipEmptyLines: "greedy" });
    const data = parsed.data ?? [];
    const headerRow = data[0] ?? [];
    const body = data.slice(1);
    const cols = body.reduce((max, row) => Math.max(max, row.length), headerRow.length);
    return { header: headerRow, rows: body, numCols: Math.max(1, cols) };
  }, [content]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    let result = q ? rows.filter((row) => row.some((cell) => cell.toLowerCase().includes(q))) : rows;
    if (sort) {
      const { key, dir } = sort;
      // oxlint-disable-next-line unicorn/no-array-sort -- `toSorted` needs a newer TS lib than this app targets
      result = [...result].sort((a, b) => {
        const left = a[key] ?? "";
        const right = b[key] ?? "";
        const leftNum = isNumeric(left);
        const rightNum = isNumeric(right);
        const cmp =
          leftNum && rightNum ? Number(left) - Number(right) : left.localeCompare(right, undefined, { numeric: true });
        return dir === "asc" ? cmp : -cmp;
      });
    }
    if (truncated && result.length > MAX_PREVIEW_ROWS) result = result.slice(0, MAX_PREVIEW_ROWS);
    return result;
  }, [rows, query, sort, truncated]);

  const colWidths = useMemo(() => {
    const widths: number[] = [];
    for (let i = 0; i < numCols; i += 1) {
      let maxLen = (header[i] ?? "").length;
      const sample = truncated ? filtered.slice(0, 200) : filtered.slice(0, 200);
      for (const row of sample) maxLen = Math.max(maxLen, (row[i] ?? "").length);
      widths.push(Math.max(80, Math.min(maxLen * 7 + 28, 340)));
    }
    return widths;
  }, [header, numCols, filtered, truncated]);

  const gridTemplate = useMemo(
    () => `${ROW_NUM_WIDTH}px ${colWidths.map((width) => `${width}px`).join(" ")}`,
    [colWidths]
  );

  const rowVirtualizer = useVirtualizer({
    count: filtered.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_HEIGHT,
    overscan: 15,
  });

  const toggleSort = (key: number) => {
    setSort((current) =>
      current?.key === key ? { key, dir: current.dir === "asc" ? "desc" : "asc" } : { key, dir: "asc" }
    );
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex shrink-0 items-center gap-2 border-b border-subtle bg-surface-1 px-2 py-1.5">
        <div className="flex items-center gap-1.5 rounded-md border border-subtle bg-layer-1 px-2 py-1">
          <SearchOutline className="size-3.5 shrink-0 text-tertiary" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search rows"
            className="w-44 bg-transparent text-caption-sm-regular text-primary outline-none placeholder:text-tertiary"
          />
        </div>
        <span className="text-caption-sm-regular text-tertiary">
          {filtered.length.toLocaleString()} rows × {numCols} columns
        </span>
        {truncated && (
          <span className="ml-auto flex items-center gap-2 text-caption-sm-regular text-warning-primary">
            Large file — showing the first {MAX_PREVIEW_ROWS.toLocaleString()} rows.{" "}
            <a
              href={vaultService.downloadUrl(workspaceSlug, projectId, file.asset_uuid)}
              className="text-accent-primary hover:underline"
            >
              Download
            </a>
          </span>
        )}
      </div>

      <div ref={scrollRef} className="min-h-0 grow overflow-auto">
        <table className="w-max min-w-full border-collapse text-caption-sm-regular">
          <thead className="sticky top-0 z-10">
            <tr className="shadow-sm grid bg-surface-2" style={{ gridTemplateColumns: gridTemplate }}>
              <th className="flex items-center justify-end border-b border-subtle px-2 py-1.5 text-right font-medium text-tertiary">
                #
              </th>
              {Array.from({ length: numCols }, (_, i) => (
                <th key={i} className="border-b border-subtle px-2 py-1.5 text-left font-medium text-secondary">
                  <button
                    type="button"
                    className="flex w-full items-center gap-1 truncate text-left hover:text-primary"
                    title={header[i] ?? `Column ${i + 1}`}
                    onClick={() => toggleSort(i)}
                  >
                    <span className="truncate">{header[i] || `Column ${i + 1}`}</span>
                    <span className="shrink-0 text-tertiary">
                      {sort?.key === i ? (sort.dir === "asc" ? "↑" : "↓") : ""}
                    </span>
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          <tbody style={{ height: rowVirtualizer.getTotalSize(), position: "relative", display: "block" }}>
            {rowVirtualizer.getVirtualItems().map((virtualItem) => {
              const row = filtered[virtualItem.index] ?? [];
              const zebra = virtualItem.index % 2 === 1;
              return (
                <tr
                  key={virtualItem.key}
                  className={zebra ? "bg-surface-1" : "bg-surface-2"}
                  style={{
                    display: "grid",
                    gridTemplateColumns: gridTemplate,
                    position: "absolute",
                    top: 0,
                    left: 0,
                    width: "100%",
                    height: ROW_HEIGHT,
                    transform: `translateY(${virtualItem.start}px)`,
                  }}
                >
                  <td className="flex items-center justify-end border-b border-subtle px-2 text-right text-tertiary">
                    {virtualItem.index + 1}
                  </td>
                  {Array.from({ length: numCols }, (_, i) => {
                    const cell = row[i] ?? "";
                    return (
                      <td
                        key={i}
                        className={
                          isNumeric(cell) ? "border-b border-subtle px-2 text-right" : "border-b border-subtle px-2"
                        }
                        title={cell}
                      >
                        <span className="block truncate">{cell}</span>
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
        {filtered.length === 0 && (
          <p className="py-8 text-center text-caption-sm-regular text-tertiary">No rows match the search.</p>
        )}
      </div>
    </div>
  );
});
