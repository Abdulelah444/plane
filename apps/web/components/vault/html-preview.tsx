/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { observer } from "mobx-react";
// plane imports
import { VaultService } from "@plane/services";
import type { TVaultFile } from "@plane/types";
// local imports
import { VisualFrame } from "@/components/copilot/visual-frame";
import { useElementSize } from "./use-element-size";

const vaultService = new VaultService();

const VIRTUAL_WIDTH = 1280;

type Props = {
  file: TVaultFile;
  workspaceSlug: string;
  projectId: string;
  /** The file's text, for the "View source" view only. */
  source: string;
  /** Full screen renders at real width (no scaling down). */
  fullscreen: boolean;
};

/** A small two-state toggle (Fit / 100%) and a View source switch. */
function Toggle(props: { options: string[]; value: number; onChange: (i: number) => void }) {
  const { options, value, onChange } = props;
  return (
    <div className="flex items-center rounded-sm border border-subtle bg-layer-1 p-0.5">
      {options.map((label, index) => (
        <button
          key={label}
          type="button"
          className={
            index === value
              ? "rounded-xs bg-accent-subtle px-2 py-0.5 text-caption-sm-regular text-accent-primary"
              : "px-2 py-0.5 text-caption-sm-regular text-tertiary hover:text-primary"
          }
          onClick={() => onChange(index)}
        >
          {label}
        </button>
      ))}
    </div>
  );
}

/**
 * The sandboxed HTML preview — the one component every preview surface uses
 * (side panel and full screen).
 *
 * The document is loaded from **its own served URL** on the API's origin, never
 * from ``srcdoc`` or a ``blob:`` URL:
 *
 * - a ``blob:`` frame cannot take a fragment navigation, so an in-document
 *   ``#tab`` link fails with "Not allowed to load local resource" and the
 *   document's ``hashchange`` never fires — clicking did nothing. A served URL
 *   navigates its own fragment normally.
 * - the server also prepends an in-memory ``localStorage``/``sessionStorage``
 *   stand-in (see ``plane/utils/vault_preview.py``): storage access *throws* in
 *   a sandboxed frame, which otherwise kills every script in the document.
 *
 * The frame itself is the shared one (`VisualFrame`): the same sandbox tokens,
 * the same error strip and the same theme channel as the editor's HTML block and
 * the chat's preview. The server supplies this document's shell, so `src` is
 * passed and the frame builds no `srcDoc`.
 *
 * The sandbox keeps the frame on an opaque origin and denies top navigation, so
 * nothing inside it can change the parent page's URL or trigger the app's
 * router. No ``<base>`` is injected.
 */
export const HtmlPreview = observer(function HtmlPreview(props: Props) {
  const { file, workspaceSlug, projectId, source, fullscreen } = props;
  const [fit, setFit] = useState(true);
  const [viewSource, setViewSource] = useState(false);
  const { ref, width, height } = useElementSize<HTMLDivElement>();

  // Fit renders at 1280px, scaled down to the pane width; 100% and fullscreen
  // render at the pane's real width.
  const effectiveFit = fit && !fullscreen;
  const scale = effectiveFit && width > 0 ? Math.min(1, width / VIRTUAL_WIDTH) : 1;

  // A fresh URL per file; the version query keeps the browser from reusing a
  // cached copy when a file is replaced in place.
  const documentUrl = `${vaultService.documentUrl(workspaceSlug, projectId, file.id)}?v=${encodeURIComponent(file.updated_at)}`;

  const frameStyle: React.CSSProperties = effectiveFit
    ? {
        width: VIRTUAL_WIDTH,
        minHeight: height > 0 ? Math.ceil(height / scale) : "100%",
        transform: `scale(${scale})`,
        transformOrigin: "0 0",
      }
    : { width: width > 0 ? width : "100%", minHeight: "100%" };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-subtle bg-surface-1 px-2 py-1.5">
        <Toggle options={["Fit", "100%"]} value={effectiveFit ? 0 : 1} onChange={(i) => setFit(i === 0)} />
        <button
          type="button"
          className="rounded-sm px-2 py-1 text-caption-sm-regular text-tertiary hover:bg-layer-1 hover:text-primary"
          onClick={() => setViewSource((v) => !v)}
        >
          {viewSource ? "Preview" : "View source"}
        </button>
      </div>
      {viewSource ? (
        <pre className="min-h-0 grow overflow-auto bg-layer-2 p-4 text-caption-sm-regular text-secondary">
          <code>{source}</code>
        </pre>
      ) : (
        <div ref={ref} className="min-h-0 grow overflow-auto bg-white">
          {/*
            The shared frame, pointed at the served document. Its own height
            messaging is not wanted here — the vault pane is a fixed viewport
            that scrolls — so `fill` hands the size to the pane instead.
          */}
          <div style={frameStyle}>
            <VisualFrame src={documentUrl} fill />
          </div>
        </div>
      )}
    </div>
  );
});
