/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { observer } from "mobx-react";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import { API_BASE_URL } from "@plane/constants";
import { useTranslation } from "@plane/i18n";
import { TemplateGenerationService } from "@plane/services";
import type { TGenerationRun, TGenerationSection } from "@plane/services";
import { cn } from "@plane/utils";
// store
import { generationTracker } from "@/store/generation-tracker.store";
import { visualBlocksIn } from "./section-visuals";
import { VisualBlockPreview } from "./visual-block-preview";

const generationService = new TemplateGenerationService();

/**
 * A generated section's draft, as a person can look at it.
 *
 * The renderer's own HTML (tables, task lists, callouts) is shown as it was
 * written; a returned visual block — a Mermaid diagram, a chart, an interactive
 * document — is drawn through the shared sandbox viewer instead of being
 * injected, because for an interactive document a preview is the only way an
 * author can tell whether it works (plan 2d).
 */
const SectionDraft = ({ html }: { html: string }) => {
  const { visuals, rest } = visualBlocksIn(html);
  return (
    <div className="preview mt-1 flex max-h-64 flex-col gap-2 overflow-auto rounded-sm border border-subtle bg-layer-2 p-2 text-body-sm-regular text-primary">
      {visuals.map(({ id, visual }) => (
        <VisualBlockPreview key={id} block={visual} />
      ))}
      {rest.trim() && <div dangerouslySetInnerHTML={{ __html: rest }} />}
    </div>
  );
};

const STATUS_LABEL: Record<string, string> = {
  queued: "Queued",
  generating: "Generating…",
  done: "Done",
  failed: "Failed",
  stopped: "Stopped",
};

/** A section with usable content of its own, even when something is still missing. */
const hasDraft = (section: TGenerationSection) => section.status === "done" || section.status === "partial";

const seconds = (ms: number) => `${(ms / 1000).toFixed(1)}s`;

type Props = {
  workspaceSlug: string;
  projectId: string;
  templateId: string;
  targetKind?: "issue" | "page";
  targetId?: string;
  /**
   * Called once per run, with the whole run and the user's per-section decisions.
   * The host merges the result into the editor in a single write.
   */
  onAccept: (result: {
    run: TGenerationRun;
    useGenerated: Record<string, boolean>;
    discarded: Record<string, boolean>;
  }) => void;
  onClose: () => void;
};

/**
 * Run a generation and show its progress.
 *
 * Starting returns at once and progress arrives over SSE, so a slow local model
 * cannot hold a request open. Each section shows queued/generating/done/failed
 * with elapsed time, a skeleton while generating, and a per-section
 * Discard / "Replace my text" / "Keep mine" choice. Accept is one action for the
 * whole run: it hands the run and the per-section decisions to the host, which
 * merges them into the editor in a single write.
 */
export const TemplateGenerationPanel = observer(function TemplateGenerationPanel(props: Props) {
  const { workspaceSlug, projectId, templateId, targetKind, targetId, onAccept, onClose } = props;
  const { t } = useTranslation();

  const [source, setSource] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [run, setRun] = useState<TGenerationRun | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isStarting, setIsStarting] = useState(false);
  const [useGenerated, setUseGenerated] = useState<Record<string, boolean>>({});
  const [discarded, setDiscarded] = useState<Record<string, boolean>>({});
  const [regenerating, setRegenerating] = useState<string | null>(null);
  // Sections that reference the one just regenerated, offered as a cascade.
  const [stale, setStale] = useState<{ key: string; heading: string }[]>([]);
  const [staleFrom, setStaleFrom] = useState<string | null>(null);
  const [cascading, setCascading] = useState(false);
  const [streamDegraded, setStreamDegraded] = useState(false);
  // Which sections' drafts the user has opened to watch them being written.
  const [revealed, setRevealed] = useState<Record<string, boolean>>({});
  const streamRef = useRef<EventSource | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  const closeStream = useCallback(() => {
    streamRef.current?.close();
    streamRef.current = null;
  }, []);

  useEffect(() => () => closeStream(), [closeStream]);

  // Poll as a fallback: a stream can be blocked by a proxy, or drop when the tab
  // sleeps. Without this the panel would sit on "Queued" forever, because the
  // stream is the only thing that ever said otherwise.
  const pollTimer = useRef<ReturnType<typeof setInterval> | null>(null);
  const stopPolling = useCallback(() => {
    if (pollTimer.current) {
      clearInterval(pollTimer.current);
      pollTimer.current = null;
    }
  }, []);

  const poll = useCallback(
    async (runId: string) => {
      try {
        const latest = await generationService.fetchRun(workspaceSlug, projectId, templateId, runId);
        setRun(latest);
        // Keep polling while the run is live OR a section is still being written:
        // a stopped run finishes the section it was on, and the panel must show
        // that section's real final state rather than freeze on "Generating…".
        const stillGenerating = latest.sections.some((section) => section.status === "generating");
        if (latest.status !== "running" && latest.status !== "pending" && !stillGenerating) stopPolling();
      } catch {
        // keep polling: the run is still on the server, and a blip must not lie
      }
    },
    [projectId, stopPolling, templateId, workspaceSlug]
  );

  const startPolling = useCallback(
    (runId: string) => {
      if (pollTimer.current) return;
      pollTimer.current = setInterval(() => void poll(runId), 1200);
    },
    [poll]
  );

  useEffect(
    () => () => {
      stopPolling();
    },
    [stopPolling]
  );

  const listen = useCallback(
    (runId: string) => {
      closeStream();
      const url = `${API_BASE_URL}/api/workspaces/${workspaceSlug}/projects/${projectId}/templates/${templateId}/generations/${runId}/stream/`;
      const stream = new EventSource(url, { withCredentials: true });
      streamRef.current = stream;

      const onProgress = (event: MessageEvent) => {
        try {
          const next = JSON.parse(event.data) as TGenerationRun;
          setRun(next);
          generationTracker.update(next.id, next);
        } catch {
          // a malformed frame is skipped; the next one carries the full run
        }
      };
      stream.addEventListener("progress", onProgress as EventListener);
      stream.addEventListener("end", ((event: MessageEvent) => {
        onProgress(event);
        closeStream();
      }) as EventListener);
      // A stream that cannot open (proxy, auth, a server that will not stream)
      // falls back to polling so the run is still followed, and says so.
      stream.addEventListener("error", () => {
        closeStream();
        setStreamDegraded(true);
        startPolling(runId);
      });
      // Belt and braces: poll as well while the stream is being established.
      startPolling(runId);
    },
    [closeStream, projectId, startPolling, templateId, workspaceSlug]
  );

  const start = async () => {
    if (!file && !source.trim()) {
      setError("Paste a source document or choose a file first.");
      return;
    }
    setError(null);
    setIsStarting(true);
    try {
      const started = await generationService.start(workspaceSlug, projectId, templateId, {
        source: file ? undefined : source,
        file: file ?? undefined,
        target_kind: targetKind,
        target_id: targetId,
      });
      setRun(started);
      // Follow it outside this panel too: closing or minimising the modal must
      // not lose the run, and the indicator needs to keep counting.
      generationTracker.start({
        workspaceSlug,
        projectId,
        templateId,
        runId: started.id,
        run: started,
        origin: targetKind === "page" ? "page" : "create-modal",
      });
      listen(started.id);
    } catch (caught) {
      setError(
        typeof caught === "object" && caught && "error" in caught
          ? String((caught as { error: unknown }).error)
          : "The generation could not start."
      );
    } finally {
      setIsStarting(false);
    }
  };

  const stop = async () => {
    if (!run) return;
    // Keep following the run: closing the stream or polling here would freeze the
    // panel on the in-flight section. The server reports "stopped" and the stream
    // or poll then shows the section's real final state.
    try {
      setRun(await generationService.stop(workspaceSlug, projectId, templateId, run.id));
    } catch (caught) {
      setError(
        typeof caught === "object" && caught && "error" in caught
          ? String((caught as { error: unknown }).error)
          : "Could not stop."
      );
    }
  };

  const regenerate = async (section: TGenerationSection) => {
    if (!run) return;
    setRegenerating(section.key);
    setStale([]);
    setStaleFrom(null);
    try {
      const result = await generationService.regenerateSection(
        workspaceSlug,
        projectId,
        templateId,
        run.id,
        section.key
      );
      setRun(await generationService.fetchRun(workspaceSlug, projectId, templateId, run.id));
      // A regenerated section can leave the ones that reference it out of date.
      if (result.may_be_out_of_date?.length) {
        setStale(result.may_be_out_of_date);
        setStaleFrom(section.heading);
      }
    } catch (caught) {
      setError(
        typeof caught === "object" && caught && "error" in caught
          ? String((caught as { error: unknown }).error)
          : "That section could not be regenerated."
      );
    } finally {
      setRegenerating(null);
    }
  };

  const regenerateDependants = async () => {
    if (!run || !staleFrom) return;
    const origin = run.sections.find((section) => section.heading === staleFrom);
    if (!origin) return;
    setCascading(true);
    try {
      const result = await generationService.regenerateDependants(
        workspaceSlug,
        projectId,
        templateId,
        run.id,
        origin.key
      );
      setRun(result.run);
      setStale([]);
      setStaleFrom(null);
    } catch (caught) {
      setError(
        typeof caught === "object" && caught && "error" in caught
          ? String((caught as { error: unknown }).error)
          : "The dependants could not be regenerated."
      );
    } finally {
      setCascading(false);
    }
  };

  const acceptedRef = useRef(false);
  const accept = () => {
    if (!run || acceptedRef.current) return;
    // Accept runs once per run: a second click must not insert sections twice.
    acceptedRef.current = true;
    onAccept({ run, useGenerated, discarded });
    onClose();
  };

  const runningSection = run?.sections.find((section) => section.status === "generating");
  const doneCount = run?.sections.filter((section) => section.status === "done").length ?? 0;
  const partialCount = run?.sections.filter((section) => section.status === "partial").length ?? 0;
  const failedCount = run?.sections.filter((section) => section.status === "failed").length ?? 0;
  const total = run?.sections.length ?? 0;
  const isRunning = run?.status === "running" || run?.status === "pending";

  return (
    <div className="flex flex-col gap-2 rounded-md border border-subtle bg-layer-1/40 p-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-body-sm-medium text-primary">{t("copilot.template_generation.title")}</span>
        {run && (
          <span className="text-caption-sm-regular text-tertiary">
            {run.provider || run.model ? `${run.provider || run.model} · ` : ""}
            {doneCount}/{total}
            {partialCount > 0 && (
              <span className="text-warning-primary">
                {" "}
                · {t("copilot.template_generation.partly_filled_count", { count: partialCount })}
              </span>
            )}
            {failedCount > 0 && (
              <span className="text-danger-primary">
                {" "}
                · {t("copilot.template_generation.failed_count", { count: failedCount })}
              </span>
            )}
          </span>
        )}
        {run && isRunning && runningSection && (
          <span className="text-caption-sm-regular text-accent-primary">· {runningSection.heading}</span>
        )}
        {streamDegraded && run && isRunning && (
          <span className="text-caption-sm-regular text-tertiary">· live updates unavailable, checking…</span>
        )}
        <button
          type="button"
          className="ml-auto rounded-sm px-1.5 py-0.5 text-caption-sm-regular text-tertiary hover:text-primary"
          onClick={() => {
            closeStream();
            stopPolling();
            onClose();
          }}
        >
          Close
        </button>
      </div>

      {!run && (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <input
              ref={fileInput}
              type="file"
              className="hidden"
              accept=".md,.markdown,.txt,.html,.htm,.pdf,.docx,.csv,.json"
              onChange={(e) => {
                const chosen = e.target.files?.[0] ?? null;
                setFile(chosen);
                if (chosen) setSource("");
              }}
            />
            <Button
              variant="secondary"
              size="sm"
              stretch="auto"
              label="Choose file"
              onClick={() => fileInput.current?.click()}
            />
            {file && <span className="truncate text-caption-sm-regular text-tertiary">{file.name}</span>}
            <span className="text-caption-sm-regular text-tertiary">
              md, txt, html, pdf, docx, csv, json · up to 10 MB
            </span>
          </div>
          <textarea
            className="min-h-24 w-full rounded-sm border border-subtle bg-layer-2 p-2 text-body-sm-regular text-primary outline-none focus:border-accent-strong"
            placeholder="Paste the source document, or choose a file above…"
            value={source}
            onChange={(e) => {
              setSource(e.target.value);
              if (e.target.value) setFile(null);
            }}
            disabled={Boolean(file)}
          />
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="primary"
              size="sm"
              stretch="auto"
              label="Generate"
              loading={isStarting}
              onClick={() => void start()}
            />
          </div>
        </>
      )}

      {run && (
        <div className="flex min-h-0 flex-1 flex-col gap-2">
          {run.source_truncated && (
            <p className="text-caption-sm-regular text-warning-primary">
              The source was cut to {run.source_limit.toLocaleString()} of {run.source_chars.toLocaleString()}{" "}
              characters.
            </p>
          )}

          <ol className="vertical-scrollbar m-0 flex max-h-64 list-none flex-col gap-1 overflow-auto p-0">
            {run.sections.map((section) => {
              const hasContent = hasDraft(section);
              const isPartial = section.status === "partial";
              const isDiscarded = Boolean(discarded[section.key]);
              const useGen = Boolean(useGenerated[section.key]);
              return (
                <li
                  key={section.key}
                  className={cn(
                    "flex flex-col gap-1 rounded-sm border p-1.5",
                    section.status === "failed"
                      ? "border-danger-subtle"
                      : isPartial
                        ? "border-warning-subtle"
                        : "border-subtle",
                    isDiscarded && "opacity-50"
                  )}
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-body-sm-medium text-primary">{section.heading}</span>
                    <span
                      className={cn(
                        "rounded-full px-1.5 py-0.5 text-caption-sm-regular",
                        section.status === "failed"
                          ? "bg-danger-subtle text-danger-primary"
                          : isPartial
                            ? "bg-warning-subtle text-warning-primary"
                            : section.status === "done"
                              ? "bg-layer-2 text-success-primary"
                              : "bg-layer-2 text-tertiary"
                      )}
                    >
                      {isPartial
                        ? t("copilot.template_generation.status_partial")
                        : (STATUS_LABEL[section.status] ?? section.status)}
                    </span>
                    {section.elapsed_ms > 0 && (
                      <span className="text-caption-sm-regular text-tertiary">{seconds(section.elapsed_ms)}</span>
                    )}
                    <div className="ml-auto flex flex-wrap items-center gap-1">
                      {hasContent && !isDiscarded && (
                        <>
                          <Button
                            variant="secondary"
                            size="sm"
                            stretch="auto"
                            label="Discard"
                            onClick={() => setDiscarded((prev) => ({ ...prev, [section.key]: true }))}
                          />
                          <Button
                            variant={useGen ? "primary" : "secondary"}
                            size="sm"
                            stretch="auto"
                            label={
                              useGen
                                ? t("copilot.template_generation.replace_my_text")
                                : t("copilot.template_generation.keep_mine")
                            }
                            onClick={() => setUseGenerated((prev) => ({ ...prev, [section.key]: !prev[section.key] }))}
                          />
                        </>
                      )}
                      {(hasContent || section.status === "failed") && (
                        <Button
                          variant="secondary"
                          size="sm"
                          stretch="auto"
                          label="Regenerate"
                          loading={regenerating === section.key}
                          onClick={() => void regenerate(section)}
                        />
                      )}
                    </div>
                  </div>

                  {section.status === "generating" && (
                    // A skeleton in place: the section's shape while it is written.
                    <div className="flex flex-col gap-1 py-1" aria-hidden>
                      <div className="h-2 w-2/3 animate-pulse rounded bg-layer-2" />
                      <div className="h-2 w-1/2 animate-pulse rounded bg-layer-2" />
                      <div className="h-2 w-5/6 animate-pulse rounded bg-layer-2" />
                      <div className="h-2 w-1/3 animate-pulse rounded bg-layer-2" />
                    </div>
                  )}
                  {hasContent && !isDiscarded && section.html && (
                    // Show what was written as soon as it lands, so the document
                    // can be watched being built rather than waiting for accept.
                    <details className="group" open={revealed[section.key] ?? false}>
                      <summary
                        className="cursor-pointer list-none text-caption-sm-regular text-tertiary hover:text-primary"
                        onClick={(event) => {
                          event.preventDefault();
                          setRevealed((prev) => ({ ...prev, [section.key]: !(prev[section.key] ?? false) }));
                        }}
                      >
                        {revealed[section.key] ? "Hide the draft" : "Show the draft"}
                      </summary>
                      {revealed[section.key] && (
                        // Our renderer's own HTML: tables, task lists, escaped
                        // values — and its visual blocks, drawn by the viewer.
                        <SectionDraft html={section.html} />
                      )}
                    </details>
                  )}
                  {isPartial && section.error && (
                    // Partly filled says what it has and what is still missing, so
                    // the section is never taken for a complete one.
                    <p className="text-caption-sm-regular text-warning-primary">
                      {t("copilot.template_generation.partly_filled")} {section.error}
                    </p>
                  )}
                  {section.status === "failed" && (
                    <div className="flex flex-col gap-1">
                      <p className="text-caption-sm-regular text-danger-primary">
                        {t("copilot.template_generation.failed_sentence", { attempts: section.attempts || 3 })}
                      </p>
                      {section.error && (
                        <details className="group">
                          <summary className="cursor-pointer list-none text-caption-sm-regular text-tertiary hover:text-primary">
                            {t("copilot.template_generation.details")}
                          </summary>
                          <p className="text-caption-sm-regular text-tertiary">{section.error}</p>
                        </details>
                      )}
                    </div>
                  )}
                </li>
              );
            })}
          </ol>

          {stale.length > 0 && (
            <div className="flex flex-col gap-1 rounded-sm border border-warning-subtle bg-warning-subtle/30 p-1.5">
              <span className="text-caption-sm-regular text-warning-primary">
                Regenerating “{staleFrom}” may have left {stale.map((item) => item.heading).join(", ")} out of date.
              </span>
              <div className="flex flex-wrap items-center gap-1.5">
                <Button
                  variant="secondary"
                  size="sm"
                  stretch="auto"
                  label={`Regenerate ${stale.length} dependant${stale.length === 1 ? "" : "s"}`}
                  loading={cascading}
                  onClick={() => void regenerateDependants()}
                />
                <Button
                  variant="secondary"
                  size="sm"
                  stretch="auto"
                  label="Keep as they are"
                  onClick={() => setStale([])}
                />
              </div>
            </div>
          )}

          {run.open_items && run.open_items.length > 0 && isRunning && (
            <p className="text-caption-sm-regular text-tertiary">
              {run.open_items.length} open question{run.open_items.length === 1 ? "" : "s"} so far.
            </p>
          )}

          <div className="flex flex-wrap items-center gap-2">
            {isRunning && (
              <Button variant="secondary" size="sm" stretch="auto" label="Stop" onClick={() => void stop()} />
            )}
            {!isRunning && (doneCount > 0 || partialCount > 0) && (
              <Button variant="primary" size="sm" stretch="auto" label="Accept" onClick={accept} />
            )}
          </div>
        </div>
      )}

      {error && <p className="text-caption-sm-regular text-danger-primary">{error}</p>}
    </div>
  );
});
