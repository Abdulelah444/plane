/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { observer } from "mobx-react";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import { cn } from "@plane/utils";
// local imports
import {
  BLOCK_TYPES,
  defaultBlock,
  describeBlock,
  type TBlockColumn,
  type TBlockField,
  type TBlockType,
  type TFormatBlock,
} from "./template-format";

type Props = {
  blocks: TFormatBlock[];
  onChange: (blocks: TFormatBlock[]) => void;
  /** Section keys + headings + column keys, offered as targets for `ref` fields. */
  sectionOptions: { key: string; heading: string; columns: string[] }[];
};

const smallInput =
  "h-8 w-full min-w-0 rounded-sm border border-subtle bg-layer-2 px-2 text-body-sm-regular text-primary outline-none focus:border-accent-strong";

/**
 * Replace one item of a list with a patched copy. Kept as a named helper (rather
 * than a `{ ...item }` spread inside `map`) so each call is a plain value update
 * with no per-item allocation on every list.
 */
const patchAt = <T,>(list: T[], index: number, patch: Partial<T>): T[] =>
  list.map((item, i) => (i === index ? { ...item, ...patch } : item));

const replaceAt = <T,>(list: T[], index: number, value: T): T[] => list.map((item, i) => (i === index ? value : item));

/**
 * The first unused `column-N` / `field-N` key for a list of keyed entries.
 * Numbering by count would reuse a key after a delete (two `column-3`s), which
 * the renderer reads as one column; numbering by the highest existing number
 * never collides.
 */
const nextKey = (entries: { key?: string }[], prefix: string): string => {
  const used = new Set(entries.map((entry) => entry.key));
  let index = 1;
  while (used.has(`${prefix}-${index}`)) index += 1;
  return `${prefix}-${index}`;
};

/**
 * One fixed checklist item. Rendered by a small component rather than inline, so
 * the row's own state (its value) is the identity, not its position.
 */
function FixedItemRow(props: {
  value: string;
  onChange: (value: string) => void;
  onRemove: () => void;
  onDuplicate: () => void;
}) {
  const { value, onChange, onRemove, onDuplicate } = props;
  return (
    <div className="flex items-center gap-1">
      <input
        className={smallInput}
        value={value}
        placeholder="Every listed test is green."
        onChange={(e) => onChange(e.target.value)}
        onBlur={() => {
          if (!value.trim()) onRemove();
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            onDuplicate();
          }
        }}
      />
      <button
        type="button"
        className="grid size-7 shrink-0 place-items-center rounded-sm text-tertiary hover:text-danger-primary"
        onClick={onRemove}
        onMouseDown={(e) => e.preventDefault()}
        aria-label="Remove fixed item"
      >
        ×
      </button>
    </div>
  );
}

/**
 * The fixed checklist items, in order. Rows are keyed by position: the item
 * text is editable, so keying by it would rebuild the row (and drop focus) on
 * every keystroke, and two blank rows would share a key.
 */
const renderFixedItems = (block: TFormatBlock, onChange: (items: string[]) => void, onDuplicate: () => void) => {
  const rows = (block.fixed_items || []).map((item, itemIndex) => (
    <FixedItemRow
      // oxlint-disable-next-line react/no-array-index-key -- the item text is editable, so a data key would rebuild the row (and drop focus) on every keystroke
      key={itemIndex}
      value={item}
      onChange={(value) => onChange(replaceAt(block.fixed_items || [], itemIndex, value))}
      onRemove={() => onChange((block.fixed_items || []).filter((_, i) => i !== itemIndex))}
      onDuplicate={onDuplicate}
    />
  ));
  return rows;
};

/** One table column (label, key, optional ref to another section). */
function ColumnRow(props: {
  column: TBlockColumn;
  sectionOptions: { key: string; heading: string; columns: string[] }[];
  onChange: (patch: Partial<TBlockColumn>) => void;
  onRemove: () => void;
}) {
  const { column, sectionOptions, onChange, onRemove } = props;
  return (
    <div className="flex flex-col gap-1 rounded-sm bg-layer-1 p-1.5">
      <div className="flex items-center gap-1">
        <input
          className={smallInput}
          value={column.label}
          placeholder="Column label"
          onChange={(e) => onChange({ label: e.target.value })}
        />
        <button
          type="button"
          className="grid size-7 shrink-0 place-items-center rounded-sm text-tertiary hover:text-danger-primary"
          onClick={onRemove}
          aria-label="Remove column"
        >
          ×
        </button>
      </div>
      <div className="flex flex-col gap-1 sm:flex-row">
        <input
          className={smallInput}
          value={column.key}
          placeholder="key"
          onChange={(e) => onChange({ key: e.target.value })}
        />
        <select
          className={smallInput}
          value={column.ref ?? ""}
          onChange={(e) => onChange({ ref: e.target.value || undefined })}
          aria-label="Reference another section"
        >
          <option value="">No reference</option>
          {sectionOptions.map((option) => (
            <optgroup key={option.key} label={`from “${option.heading}”`}>
              {option.columns.map((columnKey) => (
                <option key={`${option.key}.${columnKey}`} value={`${option.key}.${columnKey}`}>
                  {columnKey}
                </option>
              ))}
            </optgroup>
          ))}
        </select>
      </div>
    </div>
  );
}

/** One card field (label, key, kind, optional ref). */
function FieldRow(props: {
  field: TBlockField;
  sectionOptions: { key: string; heading: string; columns: string[] }[];
  onChange: (patch: Partial<TBlockField>) => void;
  onRemove: () => void;
}) {
  const { field, sectionOptions, onChange, onRemove } = props;
  return (
    <div className="flex flex-col gap-1 rounded-sm bg-layer-1 p-1.5">
      <div className="flex items-center gap-1">
        <input
          className={smallInput}
          value={field.label}
          placeholder="Field label"
          onChange={(e) => onChange({ label: e.target.value })}
        />
        <button
          type="button"
          className="grid size-7 shrink-0 place-items-center rounded-sm text-tertiary hover:text-danger-primary"
          onClick={onRemove}
          aria-label="Remove field"
        >
          ×
        </button>
      </div>
      <div className="flex flex-col gap-1 sm:flex-row">
        <input
          className={smallInput}
          value={field.key}
          placeholder="key"
          onChange={(e) => onChange({ key: e.target.value })}
        />
        <select
          className={smallInput}
          value={field.kind}
          onChange={(e) => onChange({ kind: e.target.value as "text" | "list" | "table" })}
          aria-label="Field kind"
        >
          <option value="text">Text</option>
          <option value="list">List</option>
          <option value="table">Table</option>
        </select>
        <select
          className={smallInput}
          value={field.ref ?? ""}
          onChange={(e) => onChange({ ref: e.target.value || undefined })}
          aria-label="Reference another section"
        >
          <option value="">No reference</option>
          {sectionOptions.map((option) => (
            <optgroup key={option.key} label={`from “${option.heading}”`}>
              {option.columns.map((columnKey) => (
                <option key={`${option.key}.${columnKey}`} value={`${option.key}.${columnKey}`}>
                  {columnKey}
                </option>
              ))}
            </optgroup>
          ))}
        </select>
      </div>
      {field.kind === "table" && (
        <div className="flex flex-col gap-1">
          <span className="text-caption-sm-regular text-secondary">Columns</span>
          {(field.columns || []).map((column, columnIndex) => (
            // oxlint-disable-next-line react/no-array-index-key -- the key is editable, so a data key would rebuild the row (and drop focus) on every keystroke
            <div key={columnIndex} className="flex items-center gap-1">
              <input
                className={smallInput}
                value={column.label}
                placeholder="Column label"
                onChange={(e) =>
                  onChange({ columns: patchAt(field.columns || [], columnIndex, { label: e.target.value }) })
                }
              />
              <input
                className={smallInput}
                value={column.key}
                placeholder="key"
                onChange={(e) =>
                  onChange({ columns: patchAt(field.columns || [], columnIndex, { key: e.target.value }) })
                }
              />
              <button
                type="button"
                className="grid size-7 shrink-0 place-items-center rounded-sm text-tertiary hover:text-danger-primary"
                onClick={() => onChange({ columns: (field.columns || []).filter((_, i) => i !== columnIndex) })}
                aria-label="Remove column"
              >
                ×
              </button>
            </div>
          ))}
          <Button
            variant="secondary"
            size="sm"
            stretch="auto"
            label="Add column"
            onClick={() =>
              onChange({
                columns: [...(field.columns || []), { key: nextKey(field.columns || [], "column"), label: "" }],
              })
            }
          />
        </div>
      )}
    </div>
  );
}

/**
 * Format builder for one template section. Usable on a phone: every control
 * stacks vertically, nothing scrolls sideways, and each block collapses to a
 * one-line summary so a ten-block section stays scannable.
 */
export const TemplateBlockBuilder = observer(function TemplateBlockBuilder(props: Props) {
  const { blocks, onChange, sectionOptions } = props;
  const [openIndex, setOpenIndex] = useState<number | null>(null);

  const patch = (index: number, next: TFormatBlock) => onChange(blocks.map((block, i) => (i === index ? next : block)));

  const remove = (index: number) => {
    onChange(blocks.filter((_, i) => i !== index));
    setOpenIndex(null);
  };

  const move = (index: number, direction: -1 | 1) => {
    const target = index + direction;
    if (target < 0 || target >= blocks.length) return;
    const next = [...blocks];
    [next[index], next[target]] = [next[target], next[index]];
    onChange(next);
    setOpenIndex(target);
  };

  /** Append a blank fixed item, refusing an exact duplicate of an existing one. */
  const addFixedItem = (index: number, block: TFormatBlock) => {
    const items = block.fixed_items || [];
    // Keys are the item text, so a blank row always has a distinct (empty) key
    // and a second blank row must not exist alongside it.
    if (items.some((item) => !item.trim())) return;
    patch(index, { ...block, fixed_items: [...items, ""] });
  };

  const add = (type: TBlockType) => {
    onChange([...blocks, defaultBlock(type, blocks.length)]);
    setOpenIndex(blocks.length);
  };

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-caption-md-medium text-secondary">Output format</span>
        <span className="text-caption-sm-regular text-tertiary">
          {blocks.length === 0 ? "Free text" : `${blocks.length} block${blocks.length === 1 ? "" : "s"}`}
        </span>
      </div>

      {blocks.length === 0 && (
        <p className="text-caption-sm-regular text-tertiary">
          Free text: the AI writes plain paragraphs. Add a block to control the shape.
        </p>
      )}

      {blocks.map((block, index) => {
        const isOpen = openIndex === index;
        return (
          // oxlint-disable-next-line react/no-array-index-key -- blocks are reordered in place and hold no per-row state; a data key (type+title) collides for two untitled blocks
          <div key={index} className="rounded-sm border border-subtle">
            <div className="flex items-center gap-1 p-1.5">
              <button
                type="button"
                className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                onClick={() => setOpenIndex(isOpen ? null : index)}
                aria-expanded={isOpen}
              >
                <span className="shrink-0 text-caption-sm-regular text-tertiary">{index + 1}</span>
                <span className="truncate text-body-sm-regular text-primary">{describeBlock(block)}</span>
              </button>
              <div className="flex shrink-0 items-center gap-0.5">
                <button
                  type="button"
                  className="grid size-7 place-items-center rounded-sm text-tertiary hover:text-primary disabled:opacity-40"
                  onClick={() => move(index, -1)}
                  disabled={index === 0}
                  aria-label="Move block up"
                >
                  ↑
                </button>
                <button
                  type="button"
                  className="grid size-7 place-items-center rounded-sm text-tertiary hover:text-primary disabled:opacity-40"
                  onClick={() => move(index, 1)}
                  disabled={index === blocks.length - 1}
                  aria-label="Move block down"
                >
                  ↓
                </button>
                <button
                  type="button"
                  className="grid size-7 place-items-center rounded-sm text-tertiary hover:text-danger-primary"
                  onClick={() => remove(index)}
                  aria-label="Remove block"
                >
                  ×
                </button>
              </div>
            </div>

            {isOpen && (
              <div className="flex flex-col gap-2 border-t border-subtle p-2">
                <label className="flex flex-col gap-1">
                  <span className="text-caption-sm-regular text-secondary">Block title (optional)</span>
                  <input
                    className={smallInput}
                    value={block.title ?? ""}
                    onChange={(e) => patch(index, { ...block, title: e.target.value })}
                    placeholder="Integration tests"
                  />
                </label>

                {block.type === "prose" && (
                  <div className="flex flex-col gap-2 sm:flex-row">
                    <label className="flex flex-1 flex-col gap-1">
                      <span className="text-caption-sm-regular text-secondary">Exactly this many lines</span>
                      <input
                        type="number"
                        min={1}
                        className={smallInput}
                        value={block.exact_lines ?? ""}
                        onChange={(e) =>
                          patch(index, {
                            ...block,
                            exact_lines: e.target.value === "" ? undefined : Number(e.target.value),
                          })
                        }
                      />
                    </label>
                    <label className="flex flex-1 flex-col gap-1">
                      <span className="text-caption-sm-regular text-secondary">At most this many lines</span>
                      <input
                        type="number"
                        min={1}
                        className={smallInput}
                        value={block.max_lines ?? ""}
                        onChange={(e) =>
                          patch(index, {
                            ...block,
                            max_lines: e.target.value === "" ? undefined : Number(e.target.value),
                          })
                        }
                      />
                    </label>
                  </div>
                )}

                {(block.type === "list" || block.type === "checklist") && (
                  <label className="flex flex-col gap-1">
                    <span className="text-caption-sm-regular text-secondary">At least this many items</span>
                    <input
                      type="number"
                      min={1}
                      className={smallInput}
                      value={block.min_items ?? ""}
                      onChange={(e) =>
                        patch(index, {
                          ...block,
                          min_items: e.target.value === "" ? undefined : Number(e.target.value),
                        })
                      }
                    />
                  </label>
                )}

                {block.type === "checklist" && (
                  <div className="flex flex-col gap-1.5">
                    <span className="text-caption-sm-regular text-secondary">
                      Fixed items (always present, in this order)
                    </span>
                    {renderFixedItems(
                      block,
                      (items) => patch(index, { ...block, fixed_items: items }),
                      () => addFixedItem(index, block)
                    )}
                    <Button
                      variant="secondary"
                      size="sm"
                      stretch="auto"
                      label="Add fixed item"
                      onClick={() => addFixedItem(index, block)}
                    />
                  </div>
                )}

                {block.type === "table" && (
                  <div className="flex flex-col gap-2">
                    <label className="flex flex-col gap-1">
                      <span className="text-caption-sm-regular text-secondary">At least this many rows</span>
                      <input
                        type="number"
                        min={1}
                        className={smallInput}
                        value={block.min_rows ?? ""}
                        onChange={(e) =>
                          patch(index, {
                            ...block,
                            min_rows: e.target.value === "" ? undefined : Number(e.target.value),
                          })
                        }
                      />
                    </label>
                    <label className="flex flex-col gap-1">
                      <span className="text-caption-sm-regular text-secondary">Row id prefix (e.g. T for T1, T2…)</span>
                      <input
                        className={smallInput}
                        value={block.row_id_prefix ?? ""}
                        maxLength={3}
                        onChange={(e) => patch(index, { ...block, row_id_prefix: e.target.value || undefined })}
                      />
                    </label>

                    <span className="text-caption-sm-regular text-secondary">Columns</span>
                    {(block.columns || []).map((column, columnIndex) => (
                      <ColumnRow
                        // oxlint-disable-next-line react/no-array-index-key -- the key is editable, so a data key would rebuild the row (and drop focus) on every keystroke and collide when two columns share a key
                        key={columnIndex}
                        column={column}
                        sectionOptions={sectionOptions}
                        onChange={(columnPatch) =>
                          patch(index, { ...block, columns: patchAt(block.columns || [], columnIndex, columnPatch) })
                        }
                        onRemove={() =>
                          patch(index, {
                            ...block,
                            columns: (block.columns || []).filter((_, i) => i !== columnIndex),
                          })
                        }
                      />
                    ))}
                    <Button
                      variant="secondary"
                      size="sm"
                      stretch="auto"
                      label="Add column"
                      onClick={() =>
                        patch(index, {
                          ...block,
                          columns: [
                            ...(block.columns || []),
                            { key: nextKey(block.columns || [], "column"), label: "" },
                          ],
                        })
                      }
                    />
                  </div>
                )}

                {block.type === "coverage" && (
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    <label className="flex flex-col gap-1">
                      <span className="text-caption-sm-regular text-secondary">Row label</span>
                      <input
                        className={smallInput}
                        value={block.rows_label ?? ""}
                        placeholder="Request"
                        onChange={(e) => patch(index, { ...block, rows_label: e.target.value })}
                      />
                    </label>
                    <label className="flex flex-col gap-1">
                      <span className="text-caption-sm-regular text-secondary">Column label</span>
                      <input
                        className={smallInput}
                        value={block.columns_label ?? ""}
                        placeholder="Test"
                        onChange={(e) => patch(index, { ...block, columns_label: e.target.value })}
                      />
                    </label>
                    <label className="flex flex-col gap-1">
                      <span className="text-caption-sm-regular text-secondary">Rows come from column</span>
                      <input
                        className={smallInput}
                        value={block.from_column ?? ""}
                        placeholder="request"
                        onChange={(e) => patch(index, { ...block, from_column: e.target.value })}
                      />
                    </label>
                    <label className="flex flex-col gap-1">
                      <span className="text-caption-sm-regular text-secondary">Columns come from column</span>
                      <input
                        className={smallInput}
                        value={block.to_column ?? ""}
                        placeholder="name"
                        onChange={(e) => patch(index, { ...block, to_column: e.target.value })}
                      />
                    </label>
                    <p className="text-caption-sm-regular text-tertiary sm:col-span-2">
                      Filled by code from the table above this block; a cell is ticked where one of its rows names both
                      values.
                    </p>
                  </div>
                )}

                {block.type === "relations" && (
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                    <label className="flex flex-col gap-1">
                      <span className="text-caption-sm-regular text-secondary">Needs column</span>
                      <input
                        className={smallInput}
                        value={block.needs_column ?? ""}
                        placeholder="from"
                        onChange={(e) => patch(index, { ...block, needs_column: e.target.value })}
                      />
                    </label>
                    <label className="flex flex-col gap-1">
                      <span className="text-caption-sm-regular text-secondary">Gives column</span>
                      <input
                        className={smallInput}
                        value={block.gives_column ?? ""}
                        placeholder="to"
                        onChange={(e) => patch(index, { ...block, gives_column: e.target.value })}
                      />
                    </label>
                    <label className="flex flex-col gap-1">
                      <span className="text-caption-sm-regular text-secondary">Reason column</span>
                      <input
                        className={smallInput}
                        value={block.what_column ?? ""}
                        placeholder="what"
                        onChange={(e) => patch(index, { ...block, what_column: e.target.value })}
                      />
                    </label>
                    <p className="text-caption-sm-regular text-tertiary sm:col-span-3">
                      The diagram is drawn by code from the table above; the model never draws it.
                    </p>
                  </div>
                )}

                {(block.type === "open_items" || block.type === "checks") && (
                  <p className="text-caption-sm-regular text-tertiary">
                    Built by code from the rest of the document. Nothing is asked of the model.
                  </p>
                )}

                {block.type === "html" && (
                  <label className="flex items-center gap-2 text-body-sm-regular text-secondary">
                    <input
                      type="checkbox"
                      checked={Boolean(block.enabled)}
                      onChange={(e) => patch(index, { ...block, enabled: e.target.checked })}
                    />
                    Let the model write HTML for this block (off by default; shown sandboxed)
                  </label>
                )}

                {(block.type === "html" || block.type === "mermaid" || block.type === "chart") && (
                  <label className="flex flex-col gap-1">
                    <span className="text-caption-sm-regular text-secondary">What it should show</span>
                    <textarea
                      className="min-h-16 w-full rounded-sm border border-subtle bg-layer-2 p-2 text-body-sm-regular text-primary outline-none focus:border-accent-strong"
                      placeholder="A diagram of how a request flows through the modules."
                      value={block.prompt ?? ""}
                      onChange={(e) => patch(index, { ...block, prompt: e.target.value })}
                    />
                  </label>
                )}

                {block.type === "cards" && (
                  <div className="flex flex-col gap-2">
                    <div className="flex flex-col gap-2 sm:flex-row">
                      <label className="flex flex-1 flex-col gap-1">
                        <span className="text-caption-sm-regular text-secondary">Id prefix (R1, R2…)</span>
                        <input
                          className={smallInput}
                          value={block.id_prefix ?? ""}
                          maxLength={3}
                          onChange={(e) => patch(index, { ...block, id_prefix: e.target.value || undefined })}
                        />
                      </label>
                      <label className="flex flex-1 flex-col gap-1">
                        <span className="text-caption-sm-regular text-secondary">Title field label</span>
                        <input
                          className={smallInput}
                          value={block.title_label ?? ""}
                          placeholder="Name"
                          onChange={(e) => patch(index, { ...block, title_label: e.target.value || undefined })}
                        />
                      </label>
                    </div>

                    <span className="text-caption-sm-regular text-secondary">Fields</span>
                    {(block.fields || []).map((field, fieldIndex) => (
                      <FieldRow
                        // oxlint-disable-next-line react/no-array-index-key -- the key is editable, so a data key would rebuild the row (and drop focus) on every keystroke and collide when two fields share a key
                        key={fieldIndex}
                        field={field}
                        sectionOptions={sectionOptions}
                        onChange={(fieldPatch) =>
                          patch(index, { ...block, fields: patchAt(block.fields || [], fieldIndex, fieldPatch) })
                        }
                        onRemove={() =>
                          patch(index, {
                            ...block,
                            fields: (block.fields || []).filter((_, i) => i !== fieldIndex),
                          })
                        }
                      />
                    ))}
                    <Button
                      variant="secondary"
                      size="sm"
                      stretch="auto"
                      label="Add field"
                      onClick={() =>
                        patch(index, {
                          ...block,
                          fields: [
                            ...(block.fields || []),
                            { key: nextKey(block.fields || [], "field"), label: "", kind: "text" },
                          ],
                        })
                      }
                    />
                  </div>
                )}
              </div>
            )}
          </div>
        );
      })}

      <div className={cn("flex flex-wrap items-center gap-1.5")}>
        {BLOCK_TYPES.map((blockType) => (
          <Button
            key={blockType.type}
            variant="secondary"
            size="sm"
            stretch="auto"
            label={`+ ${blockType.label}`}
            onClick={() => add(blockType.type)}
          />
        ))}
        {blocks.length > 0 && (
          <Button variant="secondary" size="sm" stretch="auto" label="Free text" onClick={() => onChange([])} />
        )}
      </div>
    </div>
  );
});
