/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
// plane imports
import { useTranslation } from "@plane/i18n";
import { cn } from "@plane/utils";
// store
import { generationTracker } from "@/store/generation-tracker.store";

type Props = {
  /** Opens the thing the run came from, so a tap returns to it. */
  onOpen?: (runId: string) => void;
};

/**
 * A small, always-visible sign that a document is being generated — or that a
 * finished run is waiting to be reviewed.
 *
 * Generation keeps running when its modal is closed or minimised, so this tells
 * the user it is still working — with a pulse, the running count and the section
 * being written — without blocking anything. A finished, unaccepted run shows
 * "Ready to review" instead, and a tap reopens that run. Nothing renders when idle.
 */
export const GenerationIndicator = observer(function GenerationIndicator(props: Props) {
  const { onOpen } = props;
  const { t } = useTranslation();
  // Read the observable list itself: the component subscribes to `tracked`, and
  // derives what it shows from it. Relying on a computed alone meant the
  // indicator could mount idle and then never re-render when a run began.
  const tracked = generationTracker.tracked;
  const active = tracked.find((item) => item.run?.status === "running" || item.run?.status === "pending");
  const ready = tracked.find(
    (item) => item.run && item.run.status !== "running" && item.run.status !== "pending" && !item.run.resolution
  );

  const item = active ?? ready;
  if (!item?.run) return null;

  const sections = item.run.sections ?? [];
  const done = sections.filter((section) => section.status === "done").length;
  const total = sections.length;
  const heading = sections.find((section) => section.status === "generating")?.heading ?? "";
  const isReady = !active && Boolean(ready);

  return (
    <button
      type="button"
      onClick={() => onOpen?.(item.runId)}
      className={cn(
        "fixed bottom-4 left-4 z-[60] flex max-w-[min(22rem,calc(100vw-2rem))] items-center gap-2 rounded-full",
        "border border-accent-subtle bg-accent-subtle/90 px-3 py-1.5 text-caption-md-medium text-accent-primary",
        "shadow-raised-200 backdrop-blur hover:bg-accent-subtle"
      )}
      aria-live="polite"
      title={
        isReady
          ? t("copilot.template_generation.ready_to_review_title")
          : t("copilot.template_generation.generating_title")
      }
    >
      {/* A pulse while running, a steady dot when ready to review. */}
      <span className="relative flex size-2 shrink-0">
        {!isReady && (
          <span className="absolute inline-flex size-full animate-ping rounded-full bg-accent-primary opacity-60" />
        )}
        <span className="relative inline-flex size-2 rounded-full bg-accent-primary" />
      </span>
      <span className="shrink-0">
        {isReady ? t("copilot.template_generation.ready_to_review") : t("copilot.template_generation.generating")}
      </span>
      {!isReady && (
        <span className="shrink-0 tabular-nums">
          {done}/{total}
        </span>
      )}
      {heading && !isReady && <span className="min-w-0 truncate text-tertiary">· {heading}</span>}
    </button>
  );
});
