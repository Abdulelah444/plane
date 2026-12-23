/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
// local imports
import type { IVisualPlacePort } from "./place-port";

/**
 * "Place" for the HTML a block shows: into another work item, an open page, or
 * the project Vault.
 *
 * A document that is already in a document is a visual the person has; taking
 * it somewhere else should not mean copying its source by hand. The write is the
 * app's own (the same `insert_visual` proposal the chat's Place menu runs), so
 * the block placed elsewhere is byte-identical and undoable like any other.
 *
 * `In this work item` is deliberately absent: the document is *already* there.
 */

type Props = {
  html: string;
  caption?: string;
  /** The port the app supplies; without it the action is not offered. */
  place?: IVisualPlacePort;
  /** The work item this block lives in (``PROJ-12``), when the host knows it. */
  identifier?: string;
};

type TState = { busy: boolean; notice?: string; failed?: boolean };

export const HtmlBlockPlace = (props: Props) => {
  const { html, caption, place, identifier } = props;
  const [state, setState] = useState<TState>({ busy: false });
  const [target, setTarget] = useState("");
  const [targetOpen, setTargetOpen] = useState(false);

  if (!place || !html.trim()) return null;

  const run = async (kind: "work_item" | "page" | "vault", id?: string) => {
    if (state.busy) return;
    setState({ busy: true });
    const outcome = await place.place({
      source: { kind: "html", html, ...(caption ? { caption } : {}) },
      target: kind,
      identifier: id,
    });
    setState({
      busy: false,
      notice: outcome.ok ? (outcome.message ?? "Placed.") : outcome.error,
      failed: !outcome.ok,
    });
    setTargetOpen(false);
  };

  return (
    <div className="flex flex-wrap items-center gap-1.5 text-caption-sm-regular">
      <button
        type="button"
        disabled={state.busy}
        className="rounded-sm border border-subtle bg-layer-1 px-1.5 py-0.5 text-tertiary hover:text-primary disabled:opacity-50"
        onClick={() => setTargetOpen((open) => !open)}
        data-testid="html-block-place"
      >
        {state.busy ? "Placing…" : "Place"}
      </button>
      {targetOpen && (
        <span className="flex flex-wrap items-center gap-1">
          <input
            type="text"
            value={target}
            placeholder="PROJ-12"
            aria-label="Work item identifier"
            className="w-28 rounded-sm border border-subtle bg-layer-1 px-1.5 py-0.5 text-primary outline-none focus:border-accent-strong"
            onChange={(event) => setTarget(event.target.value)}
            onKeyDown={(event) => {
              if (event.key !== "Enter" || !target.trim()) return;
              void run("work_item", target.trim());
            }}
          />
          <button
            type="button"
            disabled={!target.trim()}
            className="rounded-sm border border-subtle px-1.5 py-0.5 text-tertiary hover:text-primary disabled:opacity-50"
            onClick={() => void run("work_item", target.trim())}
            data-testid="html-block-place-work-item"
          >
            Into a work item
          </button>
          <button
            type="button"
            className="rounded-sm border border-subtle px-1.5 py-0.5 text-tertiary hover:text-primary"
            onClick={() => void run("page")}
            data-testid="html-block-place-page"
          >
            Into a new page
          </button>
          <button
            type="button"
            className="rounded-sm border border-subtle px-1.5 py-0.5 text-tertiary hover:text-primary"
            onClick={() => void run("vault")}
            data-testid="html-block-place-vault"
          >
            Save to the Vault
          </button>
        </span>
      )}
      {identifier && !targetOpen && (
        <span className="text-caption-xs-regular text-tertiary">This document is in {identifier}.</span>
      )}
      {state.notice && (
        <span
          role="status"
          className={state.failed ? "text-danger-primary" : "text-tertiary"}
          data-testid="html-block-place-notice"
        >
          {state.notice}
        </span>
      )}
    </div>
  );
};
