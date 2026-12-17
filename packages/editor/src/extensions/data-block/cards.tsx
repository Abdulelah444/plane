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
import type { TDataBlockCommentHandlers } from "./extension";
import type { TCard, TCardField, TCardsData } from "./types";
import { newBlockId } from "./types";

type Props = {
  data: TCardsData;
  /** Whether the host allows editing (read-only view passes false). */
  editable: boolean;
  onChange: (data: TCardsData) => void;
  onDelete: () => void;
  /** The block's stable id, set on the wrapper so a thread can be attributed. */
  blockId?: string;
  /** Open comment threads inside this block, for the count badge. */
  threadCount?: number;
  onOpenThreads?: () => void;
};

export const isRefusalField = (field: TCardField): boolean =>
  field.tone === "refusal" || /refus/i.test(field.key) || /refus/i.test(field.label);

export const asList = (value: string | string[]): string[] => (Array.isArray(value) ? value : value ? [value] : []);

export const matches = (card: TCard, query: string): boolean => {
  if (!query) return true;
  const needle = query.toLowerCase();
  if (card.id.toLowerCase().includes(needle) || card.title.toLowerCase().includes(needle)) return true;
  return card.fields.some(
    (field) =>
      field.label.toLowerCase().includes(needle) ||
      asList(field.value).some((item) => String(item).toLowerCase().includes(needle))
  );
};

/**
 * Cards grid: one card per record, each with an id, a title and fields. List
 * fields show as chips, refusal fields in red. Search and filter sit above the
 * grid; each card collapses. The whole block is edited through its form — never
 * by typing into the structure.
 */
export const CardsGrid = (props: Props) => {
  const { data, editable, onChange, onDelete, blockId, threadCount = 0, onOpenThreads } = props;
  const [query, setQuery] = useState("");
  const [onlyRefusals, setOnlyRefusals] = useState(false);
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const [editingCard, setEditingCard] = useState<TCard | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const refusalCount = useMemo(
    () =>
      data.cards.filter((card) => card.fields.some((field) => isRefusalField(field) && asList(field.value).length > 0))
        .length,
    [data.cards]
  );

  const visible = useMemo(
    () =>
      data.cards.filter((card) => {
        if (!matches(card, query)) return false;
        if (onlyRefusals) {
          return card.fields.some((field) => isRefusalField(field) && asList(field.value).length > 0);
        }
        return true;
      }),
    [data.cards, query, onlyRefusals]
  );

  const saveCard = (card: TCard) => {
    const exists = data.cards.some((existing) => existing.id === card.id);
    const cards = exists
      ? data.cards.map((existing) => (existing.id === card.id ? card : existing))
      : [...data.cards, card];
    onChange({ ...data, cards });
    setEditingCard(null);
  };

  const removeCard = (id: string) => {
    onChange({ ...data, cards: data.cards.filter((card) => card.id !== id) });
    setEditingCard(null);
  };

  const nextId = () => `C${data.cards.length + 1}`;

  return (
    <NodeViewWrapper className="data-block data-block-cards my-3" data-block-kind="cards" data-block-id={blockId}>
      {/* min-w-0 + break-words keep this readable even if it is embedded in a
          narrow container (a table cell); the controls wrap instead of squashing. */}
      <div className="@container min-w-0 rounded-md border border-subtle">
        <div className="flex flex-wrap items-center gap-2 border-b border-subtle p-2">
          <span className="text-body-sm-medium text-primary">{data.title || "Cards"}</span>
          <span className="text-caption-sm-regular text-tertiary">
            {data.cards.length} card{data.cards.length === 1 ? "" : "s"}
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
          <div className="ml-auto flex flex-wrap items-center gap-1.5">
            <input
              className="h-7 w-full min-w-0 rounded-sm border border-subtle bg-layer-2 px-2 text-caption-sm-regular text-primary outline-none focus:border-accent-strong sm:w-40"
              placeholder="Search cards…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              aria-label="Search cards"
            />
            {refusalCount > 0 && (
              <Button
                variant={onlyRefusals ? "primary" : "secondary"}
                size="sm"
                stretch="auto"
                label={`Has refusals (${refusalCount})`}
                onClick={() => setOnlyRefusals((value) => !value)}
              />
            )}
            {editable && (
              <Button
                variant="secondary"
                size="sm"
                stretch="auto"
                label="+ Card"
                onClick={() => setEditingCard({ id: nextId(), title: "", fields: [] })}
              />
            )}
          </div>
        </div>

        {visible.length === 0 ? (
          <p className="p-3 text-caption-sm-regular text-tertiary">
            {data.cards.length === 0 ? "No cards yet." : "No card matches the search."}
          </p>
        ) : (
          <div className="grid min-w-0 grid-cols-1 gap-2 p-2 [@container(min-width:28rem)]:grid-cols-2">
            {visible.map((card) => {
              const isCollapsed = Boolean(collapsed[card.id]);
              return (
                <div
                  key={card.id}
                  data-card-id={card.id}
                  className="flex min-w-0 flex-col rounded-sm border border-subtle bg-layer-1"
                >
                  <div className="flex items-start gap-1 p-1.5">
                    <button
                      type="button"
                      className="flex min-w-0 flex-1 items-start gap-1.5 text-left"
                      onClick={() => setCollapsed((prev) => ({ ...prev, [card.id]: !isCollapsed }))}
                      aria-expanded={!isCollapsed}
                    >
                      <span className="font-mono shrink-0 rounded-sm bg-accent-subtle px-1.5 py-0.5 text-caption-sm-regular text-accent-primary">
                        {card.id}
                      </span>
                      <span className="min-w-0 truncate text-body-sm-medium text-primary">
                        {card.title || "Untitled"}
                      </span>
                    </button>
                    {editable && (
                      <button
                        type="button"
                        className="shrink-0 rounded-sm px-1 text-caption-sm-regular text-tertiary hover:text-primary"
                        onClick={() => setEditingCard(card)}
                      >
                        Edit
                      </button>
                    )}
                  </div>

                  {!isCollapsed && (
                    <dl className="flex flex-col gap-1 px-1.5 pb-1.5">
                      {card.fields.map((field) => {
                        const refusal = isRefusalField(field);
                        const values = asList(field.value);
                        return (
                          <div key={field.key} data-field-key={field.key} className="flex flex-col gap-0.5">
                            <dt className="text-caption-sm-regular text-tertiary">{field.label}</dt>
                            <dd
                              className={cn(
                                "m-0 min-w-0 text-body-sm-regular",
                                refusal ? "text-danger-primary" : "text-primary"
                              )}
                            >
                              {field.kind === "list" ? (
                                <span className="flex flex-wrap gap-1">
                                  {values.length === 0 ? (
                                    <span className="text-tertiary">—</span>
                                  ) : (
                                    values.map((value) => (
                                      <span
                                        key={value}
                                        className={cn(
                                          "rounded-full px-1.5 py-0.5 text-caption-sm-regular",
                                          refusal ? "bg-danger-subtle text-danger-primary" : "bg-layer-2 text-secondary"
                                        )}
                                      >
                                        {value}
                                      </span>
                                    ))
                                  )}
                                </span>
                              ) : (
                                <span className={cn("break-words", refusal && "font-medium")}>{values[0] || "—"}</span>
                              )}
                            </dd>
                          </div>
                        );
                      })}
                    </dl>
                  )}
                </div>
              );
            })}
          </div>
        )}

        {editingCard && (
          <CardForm
            card={editingCard}
            isNew={!data.cards.some((card) => card.id === editingCard.id)}
            onCancel={() => setEditingCard(null)}
            onSave={saveCard}
            onDelete={() => removeCard(editingCard.id)}
          />
        )}

        <div className="flex items-center justify-end gap-2 border-t border-subtle p-1.5">
          {confirmDelete ? (
            <>
              <span className="mr-auto text-caption-sm-regular text-danger-primary">
                Delete this whole cards block?
              </span>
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

type CardFormProps = {
  card: TCard;
  isNew: boolean;
  onSave: (card: TCard) => void;
  onCancel: () => void;
  onDelete: () => void;
};

/** Edit one card as a unit: id, title, and each field's value. */
const CardForm = (props: CardFormProps) => {
  const { card, isNew, onSave, onCancel, onDelete } = props;
  const [draft, setDraft] = useState<TCard>(card);

  const setField = (index: number, patch: Partial<TCardField>) =>
    setDraft((prev) => ({
      ...prev,
      fields: prev.fields.map((field, i) => (i === index ? { ...field, ...patch } : field)),
    }));

  return (
    <div className="flex flex-col gap-2 border-t border-subtle bg-layer-1/60 p-2">
      <span className="text-caption-md-medium text-secondary">{isNew ? "New card" : `Edit ${card.id}`}</span>

      <div className="flex flex-wrap gap-2">
        <label className="flex w-20 flex-col gap-1">
          <span className="text-caption-sm-regular text-tertiary">Id</span>
          <input
            className="h-7 rounded-sm border border-subtle bg-layer-2 px-2 text-body-sm-regular text-primary outline-none"
            value={draft.id}
            onChange={(e) => setDraft({ ...draft, id: e.target.value })}
          />
        </label>
        <label className="flex min-w-0 flex-1 flex-col gap-1">
          <span className="text-caption-sm-regular text-tertiary">Title</span>
          <input
            className="h-7 w-full rounded-sm border border-subtle bg-layer-2 px-2 text-body-sm-regular text-primary outline-none"
            placeholder="Create an invitation"
            value={draft.title}
            onChange={(e) => setDraft({ ...draft, title: e.target.value })}
          />
        </label>
      </div>

      {draft.fields.map((field, index) => (
        <div key={field.key} className="flex flex-col gap-1 rounded-sm border border-subtle p-1.5">
          <div className="flex flex-wrap items-center gap-1.5">
            <input
              className="h-7 min-w-0 flex-1 rounded-sm border border-subtle bg-layer-2 px-2 text-caption-sm-regular text-primary outline-none"
              value={field.label}
              placeholder="Field label"
              onChange={(e) => setField(index, { label: e.target.value })}
            />
            <select
              className="h-7 rounded-sm border border-subtle bg-layer-2 px-1 text-caption-sm-regular text-primary outline-none"
              value={field.kind ?? "text"}
              onChange={(e) => setField(index, { kind: e.target.value as TCardField["kind"] })}
              aria-label="Field kind"
            >
              <option value="text">Text</option>
              <option value="list">List</option>
            </select>
            <label className="flex items-center gap-1 text-caption-sm-regular text-tertiary">
              <input
                type="checkbox"
                checked={isRefusalField(field)}
                onChange={(e) => setField(index, { tone: e.target.checked ? "refusal" : "default" })}
              />
              refusal
            </label>
          </div>
          {field.kind === "list" ? (
            <textarea
              className="min-h-14 w-full rounded-sm border border-subtle bg-layer-2 p-1.5 text-caption-sm-regular text-primary outline-none"
              placeholder="One item per line"
              value={asList(field.value).join("\n")}
              onChange={(e) => setField(index, { value: e.target.value.split("\n") })}
            />
          ) : (
            <input
              className="h-7 w-full rounded-sm border border-subtle bg-layer-2 px-2 text-caption-sm-regular text-primary outline-none"
              placeholder="Value"
              value={asList(field.value)[0] ?? ""}
              onChange={(e) => setField(index, { value: e.target.value })}
            />
          )}
        </div>
      ))}

      <div className="flex flex-wrap items-center gap-1.5">
        <Button
          variant="secondary"
          size="sm"
          stretch="auto"
          label="+ Field"
          onClick={() =>
            setDraft((prev) => ({
              ...prev,
              fields: [...prev.fields, { key: `field-${prev.fields.length + 1}`, label: "", value: "", kind: "text" }],
            }))
          }
        />
        <Button variant="primary" size="sm" stretch="auto" label="Save card" onClick={() => onSave(draft)} />
        <Button variant="secondary" size="sm" stretch="auto" label="Cancel" onClick={onCancel} />
        {!isNew && (
          <button
            type="button"
            className="ml-auto rounded-sm px-1.5 py-0.5 text-caption-sm-regular text-danger-primary"
            onClick={onDelete}
          >
            Remove card
          </button>
        )}
      </div>
    </div>
  );
};

/** The tiptap node view for a cards block. */
export const CardsBlockView = (props: NodeViewProps) => {
  const data = (props.node.attrs.data as TCardsData | null) ?? { kind: "cards", cards: [] };
  const blockId = (props.node.attrs.blockId as string) || "";
  const handlers = (props.extension.storage as { handlers?: TDataBlockCommentHandlers } | undefined)?.handlers;
  const threadCount = handlers?.getThreadCount?.(blockId) ?? 0;
  return (
    <CardsGrid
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

/** Build a fresh cards block from generated or hand-entered data. */
export const makeCardsData = (cards: TCard[], title?: string): TCardsData => ({
  kind: "cards",
  title,
  cards: cards.map((card) => ({ ...card, id: card.id || newBlockId() })),
});
