/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { observer } from "mobx-react";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import { Icon } from "@makeplane/propel/components/icon";
import { IconButton } from "@makeplane/propel/components/icon-button";
import { LinearProgress } from "@makeplane/propel/components/linear-progress";
import {
  Dialog,
  DialogActions,
  DialogAside,
  DialogClose,
  DialogCloseGroup,
  DialogContent,
  DialogHeader,
  DialogHeading,
  DialogInfo,
  DialogMain,
  DialogPanes,
  DialogTitle,
  DialogToolbar,
} from "@makeplane/propel/components/dialog";
import {
  ArrowNarrowLeftOutline,
  CircleDashedOutline,
  CircleOutline,
  CloseCircleOutline,
  CloseOutline,
  FlagOutline,
  InfoOutline,
  MinimizeOutline,
  StopCircleOutline,
  TickCircleOutline,
  WarningCircleOutline,
} from "@makeplane/propel/icons";
import { API_BASE_URL } from "@plane/constants";
import { useTranslation } from "@plane/i18n";
import { TemplateGenerationService } from "@plane/services";
import type { TGenerationRun, TGenerationSection } from "@plane/services";
import { cn } from "@plane/utils";
// components
import { RichTextEditor } from "@/components/editor/rich-text";
// store
import { generationTracker } from "@/store/generation-tracker.store";
import { useWorkspace } from "@/hooks/store/use-workspace";

const generationService = new TemplateGenerationService();

/** A section with usable content of its own, even when something is still missing. */
const hasDraft = (section: TGenerationSection) => section.status === "done" || section.status === "partial";

const seconds = (ms: number) => `${(ms / 1000).toFixed(1)}s`;

/** The status icon for a section row, so colour is never the only signal. */
const StatusIcon = ({
  section,
  discarded,
  useGen,
}: {
  section: TGenerationSection;
  discarded: boolean;
  useGen: boolean;
}) => {
  if (discarded) return <CloseCircleOutline className="size-4 text-tertiary" />;
  if (useGen) return <TickCircleOutline className="size-4 text-success-primary" />;
  switch (section.status) {
    case "done":
      return <TickCircleOutline className="size-4 text-success-primary" />;
    case "partial":
      return <WarningCircleOutline className="size-4 text-warning-primary" />;
    case "failed":
      return <CloseCircleOutline className="size-4 text-danger-primary" />;
    case "stopped":
      return <StopCircleOutline className="size-4 text-tertiary" />;
    case "generating":
      return <CircleDashedOutline className="size-4 animate-spin text-accent-primary" />;
    default:
      return <CircleOutline className="size-4 text-tertiary" />;
  }
};

/** The word shown for a section's status, including the user's per-section decisions. */
const statusWord = (
  section: TGenerationSection,
  discarded: boolean,
  useGen: boolean,
  t: (k: string) => string
): string => {
  if (discarded) return t("copilot.template_generation.status_discarded");
  if (useGen) return t("copilot.template_generation.status_kept_mine");
  // A code-built section (open items, checks) is never "Done" with nothing to
  // show: it is "Built from the other sections".
  if (section.source === "collected" && section.status === "done") return t("copilot.template_generation.status_built");
  if (section.status === "partial") return t("copilot.template_generation.status_partial");
  const key = {
    queued: "status_queued",
    generating: "status_writing",
    done: "status_done",
    failed: "status_failed",
    stopped: "status_stopped",
  }[section.status];
  return key ? t(`copilot.template_generation.${key}`) : section.status;
};

type Props = {
  workspaceSlug: string;
  projectId: string;
  templateId: string;
  /** The template's name, for the window header. */
  templateName?: string;
  targetKind?: "issue" | "page" | "new_issue";
  targetId?: string;
  /**
   * Reopen an existing run instead of showing a blank form. When set, the panel
   * fetches this run on mount, shows its source again and follows it — so a
   * close, minimise, reload or navigation never loses the run.
   */
  initialRunId?: string;
  /**
   * The section to select (and show) when the panel opens on an existing run.
   * Used by the in-document "Regenerate" button, which reopens the run focused
   * on the one section it was asked to rewrite.
   */
  initialSectionKey?: string;
  /**
   * The typed create-dialog draft (title and description) to keep with a run for
   * a new, unsaved work item, so Accept has somewhere to land. Read at start time.
   */
  getDraft?: () => { title: string; html: string };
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
 * Run a generation and show its progress in a dedicated window.
 *
 * The window is a full-height two-pane dialog: the section list on the left, the
 * selected section's draft on the right at document width (rendered by the
 * editor's own read-only renderer, so tables, cards, checklists and diagrams look
 * exactly as they will in the final document). A pinned header carries the
 * template, source, model and progress; a pinned footer carries Stop / Accept.
 *
 * Starting returns at once and progress arrives over SSE, so a slow local model
 * cannot hold a request open. Accept is one action for the whole run: it hands the
 * run and the per-section decisions to the host, which merges them into the editor
 * in a single write.
 */
export const TemplateGenerationPanel = observer(function TemplateGenerationPanel(props: Props) {
  const {
    workspaceSlug,
    projectId,
    templateId,
    templateName,
    targetKind,
    targetId,
    initialRunId,
    initialSectionKey,
    getDraft,
    onAccept,
    onClose,
  } = props;
  const { t } = useTranslation();
  const { getWorkspaceBySlug } = useWorkspace();
  const workspaceId = getWorkspaceBySlug(workspaceSlug)?.id;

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
  // Stop is disabled for the first second after a run starts: on a phone the Stop
  // button renders where Generate was, so a double click on Generate would
  // otherwise stop the run at once.
  const [stopDisabled, setStopDisabled] = useState(false);
  // The section whose draft is shown in the right pane. The section being written
  // is auto-selected unless the user picked another.
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [userPicked, setUserPicked] = useState(false);
  // On a phone the list and the section view are two steps.
  const [mobileView, setMobileView] = useState<"list" | "section">("list");
  const [isPhone, setIsPhone] = useState(false);
  const streamRef = useRef<EventSource | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLOListElement>(null);
  const detailRef = useRef<HTMLDivElement>(null);

  // The phone breakpoint (under 820px) drives the two-step list/section layout.
  useLayoutEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return;
    const query = window.matchMedia("(max-width: 819px)");
    const update = () => setIsPhone(query.matches);
    update();
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);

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
        // that section's real final state rather than freeze on "Writing".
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

  // Reopen an existing run: fetch it, show its source again, and follow it. This
  // is how a close, minimise, reload or navigation returns to the same run.
  useEffect(() => {
    if (!initialRunId) return;
    let cancelled = false;
    (async () => {
      try {
        const existing = await generationService.fetchRun(workspaceSlug, projectId, templateId, initialRunId);
        if (cancelled) return;
        setRun(existing);
        setSource(existing.source_text || "");
        if (initialSectionKey && existing.sections.some((section) => section.key === initialSectionKey)) {
          setSelectedKey(initialSectionKey);
          setUserPicked(true);
        }
        generationTracker.start({
          workspaceSlug,
          projectId,
          templateId,
          runId: existing.id,
          run: existing,
          origin: targetKind === "page" ? "page" : "create-modal",
        });
        if (existing.status === "running" || existing.status === "pending") {
          listen(existing.id);
        }
      } catch {
        if (!cancelled) setError(t("copilot.template_generation.error_reopen"));
      }
    })();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialRunId]);

  const start = async () => {
    if (!file && !source.trim()) {
      setError(t("copilot.template_generation.error_paste_source"));
      return;
    }
    // Starting a second run on the same saved work item or page asks first: an
    // unfinished or unaccepted run already exists for that target, and a new run
    // would orphan it. A new, unsaved item has no stable identity, so its run is
    // reopened through the indicator instead.
    if (targetKind === "issue" || targetKind === "page") {
      try {
        const existing = await generationService.list(workspaceSlug, projectId, templateId, targetKind, targetId ?? "");
        if (existing.length > 0 && !window.confirm(t("copilot.template_generation.confirm_second_run"))) {
          return;
        }
      } catch {
        // A list that cannot be read must not block starting.
      }
    }
    setError(null);
    setIsStarting(true);
    try {
      const draft = getDraft?.();
      const started = await generationService.start(workspaceSlug, projectId, templateId, {
        source: file ? undefined : source,
        file: file ?? undefined,
        target_kind: targetKind,
        target_id: targetId,
        draft_html: draft?.html,
        draft_title: draft?.title,
      });
      setRun(started);
      // Stop is disabled for the first second so a double click on Generate (which
      // on a phone lands where Stop appears) cannot stop the run at once.
      setStopDisabled(true);
      window.setTimeout(() => setStopDisabled(false), 1000);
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
          : t("copilot.template_generation.error_start")
      );
    } finally {
      setIsStarting(false);
    }
  };

  const stop = async () => {
    if (!run) return;
    // Stop is disabled for the first second after a run starts (a double click on
    // Generate lands where Stop appears on a phone). Guard here too, not only on
    // the button, so no code path can stop a run in its first second.
    if (stopDisabled) return;
    // Keep following the run: closing the stream or polling here would freeze the
    // panel on the in-flight section. The server reports "stopped" and the stream
    // or poll then shows the section's real final state.
    try {
      setRun(await generationService.stop(workspaceSlug, projectId, templateId, run.id));
    } catch (caught) {
      setError(
        typeof caught === "object" && caught && "error" in caught
          ? String((caught as { error: unknown }).error)
          : t("copilot.template_generation.error_stop")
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
          : t("copilot.template_generation.error_regenerate")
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
          : t("copilot.template_generation.error_regenerate_dependants")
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
    // Record the decision on the server so the run stops waiting ("Ready to
    // review") and the 14-day cleanup keeps it.
    void generationService.resolve(workspaceSlug, projectId, templateId, run.id, "accepted").catch(() => undefined);
    generationTracker.stop(run.id);
    onAccept({ run, useGenerated, discarded });
    onClose();
  };

  const dismiss = () => {
    if (!run) return;
    // Dismissing is a person's judgement: the run stops waiting and is kept.
    void generationService.resolve(workspaceSlug, projectId, templateId, run.id, "dismissed").catch(() => undefined);
    generationTracker.stop(run.id);
    onClose();
  };

  const runningSection = run?.sections.find((section) => section.status === "generating");
  const doneCount = run?.sections.filter((section) => section.status === "done").length ?? 0;
  const partialCount = run?.sections.filter((section) => section.status === "partial").length ?? 0;
  const total = run?.sections.length ?? 0;
  const isRunning = run?.status === "running" || run?.status === "pending";
  const finishedCount = doneCount + partialCount;
  const openItems = run?.open_items ?? [];
  const flags = run?.checks ?? [];

  // Esc and the header close never discard silently: once the run is finished
  // they ask "Close without accepting?" before closing. While it runs, closing
  // stays a minimise (TG3 makes it a real minimise).
  const [confirmClose, setConfirmClose] = useState(false);
  const requestClose = useCallback(() => {
    if (run && !isRunning) {
      setConfirmClose(true);
    } else {
      onClose();
    }
  }, [run, isRunning, onClose]);

  // The section shown in the right pane: the user's pick, else the one being written.
  const selectedSection = useMemo(() => {
    if (!run) return null;
    if (selectedKey) {
      const picked = run.sections.find((section) => section.key === selectedKey);
      if (picked) return picked;
    }
    return runningSection ?? run.sections[0] ?? null;
  }, [run, selectedKey, runningSection]);

  // Auto-select the section being written, unless the user picked another.
  useEffect(() => {
    if (userPicked || !runningSection) return;
    setSelectedKey(runningSection.key);
  }, [runningSection, userPicked]);

  // Keep the selected row in view while it is being written.
  useEffect(() => {
    if (!selectedKey || !listRef.current) return;
    const row = listRef.current.querySelector<HTMLElement>(`[data-section-key="${selectedKey}"]`);
    row?.scrollIntoView({ block: "nearest" });
  }, [selectedKey]);

  // Announce progress once per finished section.
  const [announcement, setAnnouncement] = useState("");
  const lastAnnounced = useRef(0);
  useEffect(() => {
    if (!run) return;
    const finished = run.sections.filter((section) => section.status === "done" || section.status === "partial").length;
    if (finished > lastAnnounced.current) {
      lastAnnounced.current = finished;
      const justFinished = run.sections.find((section) => section.status === "done" || section.status === "partial");
      setAnnouncement(
        justFinished
          ? t("copilot.template_generation.announce_finished", {
              heading: justFinished.heading,
              done: finished,
              total: run.sections.length,
            })
          : t("copilot.template_generation.announce_count", {
              done: finished,
              total: run.sections.length,
            })
      );
    }
  }, [run, t]);

  const selectSection = (key: string) => {
    setSelectedKey(key);
    setUserPicked(true);
    setMobileView("section");
  };

  const openSection = (key: string) => {
    setSelectedKey(key);
    setUserPicked(true);
    setMobileView("section");
  };

  // Keyboard: arrows move in the list, Enter opens, shortcuts for the actions.
  const onListKeyDown = (event: React.KeyboardEvent) => {
    if (!run) return;
    const keys = run.sections.map((section) => section.key);
    const index = keys.indexOf(selectedSection?.key ?? "");
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const next = event.key === "ArrowDown" ? Math.min(index + 1, keys.length - 1) : Math.max(index - 1, 0);
      setSelectedKey(keys[next]);
      setUserPicked(true);
    } else if (event.key === "Enter") {
      event.preventDefault();
      if (selectedSection) openSection(selectedSection.key);
    } else if (event.altKey && !event.ctrlKey && !event.metaKey) {
      // Shortcuts for the selected section's actions and the run's footer.
      if (event.key === "d" || event.key === "D") {
        event.preventDefault();
        if (selectedSection && hasDraft(selectedSection) && !discarded[selectedSection.key]) {
          setDiscarded((prev) => ({ ...prev, [selectedSection.key]: true }));
        }
      } else if (event.key === "r" || event.key === "R") {
        event.preventDefault();
        if (selectedSection && (hasDraft(selectedSection) || selectedSection.status === "failed")) {
          void regenerate(selectedSection);
        }
      } else if (event.key === "s" || event.key === "S") {
        event.preventDefault();
        if (isRunning && !stopDisabled) void stop();
      } else if (event.key === "a" || event.key === "A") {
        event.preventDefault();
        if (!isRunning && acceptCount > 0) accept();
      }
    }
  };

  // Esc must not discard silently: Base UI's nested-dialog Esc routing can close
  // the outer create modal first, so intercept Esc at the document level while
  // this window is open and ask "Close without accepting?" when finished.
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      // Only the topmost dialog (this window) should answer Esc; the confirm
      // dialog, when open, is above it and handles its own Esc.
      if (confirmClose) return;
      event.preventDefault();
      event.stopPropagation();
      requestClose();
    };
    document.addEventListener("keydown", onKeyDown, true);
    return () => document.removeEventListener("keydown", onKeyDown, true);
  }, [confirmClose, requestClose]);

  const acceptCount = run?.sections.filter((section) => hasDraft(section) && !discarded[section.key]).length ?? 0;

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) requestClose();
      }}
      disablePointerDismissal
    >
      <DialogContent size="xl" height="fixed">
        <div className="sr-only">
          <DialogTitle>{t("copilot.template_generation.title")}</DialogTitle>
        </div>
        {/* Progress is announced once per finished section, never on every poll. */}
        <div aria-live="polite" className="sr-only">
          {announcement}
        </div>

        {/* Header (pinned): template · source · model · progress · current section · minimise · close. */}
        <DialogToolbar>
          <div className="flex min-w-0 flex-1 flex-col gap-1">
            <div className="flex min-w-0 items-center gap-2 text-body-xs-regular">
              <span className="truncate text-primary">{templateName ?? t("copilot.template_generation.title")}</span>
              {run && (
                <span className="truncate text-tertiary">
                  {run.source_name
                    ? t("copilot.template_generation.source_chars", {
                        name: run.source_name,
                        chars: run.source_chars.toLocaleString(),
                      })
                    : ""}
                  {run.provider || run.model ? ` · ${run.provider || run.model}` : ""}
                </span>
              )}
            </div>
            {run && (
              <div className="flex items-center gap-2">
                <span className="shrink-0 text-caption-sm-regular text-tertiary">
                  {t("copilot.template_generation.sections_progress", { done: finishedCount, total })}
                </span>
                <LinearProgress
                  value={total ? (finishedCount / total) * 100 : 0}
                  size="sm"
                  variant="brand"
                  showValue={false}
                  aria-label={t("copilot.template_generation.progress_label")}
                />
                {isRunning && runningSection && (
                  <span className="shrink-0 text-caption-sm-regular text-accent-primary">
                    · {runningSection.heading}
                  </span>
                )}
                {streamDegraded && isRunning && (
                  <span className="shrink-0 text-caption-sm-regular text-tertiary">
                    {t("copilot.template_generation.live_updates_unavailable")}
                  </span>
                )}
              </div>
            )}
          </div>
          <div className="flex shrink-0 items-center gap-1">
            <IconButton
              variant="ghost"
              size="xs"
              icon={<Icon icon={MinimizeOutline} />}
              aria-label={t("copilot.template_generation.minimise")}
              onClick={() => {
                closeStream();
                stopPolling();
                onClose();
              }}
            />
            <DialogCloseGroup>
              <IconButton
                variant="ghost"
                size="xs"
                icon={<Icon icon={CloseOutline} />}
                aria-label={t("copilot.template_generation.close")}
                render={<DialogClose />}
              />
            </DialogCloseGroup>
          </div>
        </DialogToolbar>

        {!run ? (
          // Source input, before the run starts.
          <DialogMain>
            <div className="flex flex-col gap-3 px-4 py-4">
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
                  label={t("copilot.template_generation.choose_file")}
                  onClick={() => fileInput.current?.click()}
                />
                {file && <span className="truncate text-caption-sm-regular text-tertiary">{file.name}</span>}
                <span className="text-caption-sm-regular text-tertiary">
                  {t("copilot.template_generation.file_hint")}
                </span>
              </div>
              <textarea
                className="min-h-24 w-full rounded-sm border border-subtle bg-layer-2 p-2 text-body-sm-regular text-primary outline-none focus:border-accent-strong"
                placeholder={t("copilot.template_generation.source_placeholder")}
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
                  label={t("copilot.template_generation.generate")}
                  loading={isStarting}
                  onClick={() => void start()}
                />
              </div>
              {error && <p className="text-caption-sm-regular text-danger-primary">{error}</p>}
            </div>
          </DialogMain>
        ) : (
          <>
            <DialogPanes>
              {/* Left pane: the section list. On a phone it is the first step. */}
              {(!isPhone || mobileView === "list") && (
                <DialogAside tabIndex={0}>
                  <ol
                    ref={listRef}
                    role="list"
                    aria-label={t("copilot.template_generation.sections")}
                    className="m-0 flex list-none flex-col gap-1 p-0"
                    onKeyDown={onListKeyDown}
                  >
                    {run.sections.map((section) => {
                      const isPartial = section.status === "partial";
                      const isDiscarded = Boolean(discarded[section.key]);
                      const useGen = Boolean(useGenerated[section.key]);
                      const isSelected = selectedSection?.key === section.key;
                      return (
                        <li
                          key={section.key}
                          data-section-key={section.key}
                          role="listitem"
                          className={cn(
                            "flex cursor-pointer flex-col gap-1 rounded-sm border p-1.5",
                            isSelected ? "border-accent-strong bg-layer-2" : "border-subtle",
                            section.status === "failed" && !isSelected && "border-danger-subtle",
                            isPartial && !isSelected && "border-warning-subtle",
                            isDiscarded && "opacity-50"
                          )}
                          onClick={() => selectSection(section.key)}
                          onKeyDown={(event) => {
                            if (event.key === "Enter") {
                              event.preventDefault();
                              openSection(section.key);
                            }
                          }}
                          tabIndex={0}
                          aria-current={isSelected ? "true" : undefined}
                        >
                          <div className="flex items-center gap-2">
                            <StatusIcon section={section} discarded={isDiscarded} useGen={useGen} />
                            <span className="min-w-0 flex-1 truncate text-body-sm-medium text-primary">
                              {section.heading}
                            </span>
                            {section.elapsed_ms > 0 && (
                              <span className="shrink-0 text-caption-sm-regular text-tertiary">
                                {seconds(section.elapsed_ms)}
                              </span>
                            )}
                          </div>
                          <div className="flex items-center gap-2 pl-6">
                            <span
                              className={cn(
                                "text-caption-sm-regular",
                                section.status === "failed"
                                  ? "text-danger-primary"
                                  : isPartial
                                    ? "text-warning-primary"
                                    : section.status === "done"
                                      ? "text-success-primary"
                                      : "text-tertiary"
                              )}
                            >
                              {statusWord(section, isDiscarded, useGen, t)}
                            </span>
                          </div>
                          {section.status === "generating" && (
                            <div className="flex flex-col gap-1 py-1 pl-6" aria-hidden>
                              <div className="h-2 w-2/3 animate-pulse rounded bg-layer-2" />
                              <div className="h-2 w-1/2 animate-pulse rounded bg-layer-2" />
                            </div>
                          )}
                        </li>
                      );
                    })}
                  </ol>
                </DialogAside>
              )}

              {/* Right pane: the selected section at document width. On a phone it is the second step. */}
              {(!isPhone || mobileView === "section") && (
                <DialogMain>
                  <div ref={detailRef} className="vertical-scrollbar flex min-h-0 flex-1 flex-col overflow-y-auto">
                    {selectedSection && (
                      <div className="flex flex-col gap-3 px-4 py-3">
                        {/* Per-section actions above the draft. */}
                        <div className="flex flex-wrap items-center gap-2">
                          {isPhone && (
                            <IconButton
                              variant="ghost"
                              size="xs"
                              icon={<Icon icon={ArrowNarrowLeftOutline} />}
                              aria-label={t("copilot.template_generation.back_to_sections")}
                              onClick={() => setMobileView("list")}
                            />
                          )}
                          <h2 className="text-body-md-medium text-primary">{selectedSection.heading}</h2>
                          <div className="ml-auto flex flex-wrap items-center gap-1.5">
                            {hasDraft(selectedSection) && !discarded[selectedSection.key] && (
                              <>
                                <Button
                                  variant="secondary"
                                  size="sm"
                                  stretch="auto"
                                  label={t("copilot.template_generation.discard_alt_d")}
                                  onClick={() => setDiscarded((prev) => ({ ...prev, [selectedSection.key]: true }))}
                                />
                                <Button
                                  variant={useGenerated[selectedSection.key] ? "primary" : "secondary"}
                                  size="sm"
                                  stretch="auto"
                                  label={
                                    useGenerated[selectedSection.key]
                                      ? t("copilot.template_generation.replace_my_text")
                                      : t("copilot.template_generation.keep_mine")
                                  }
                                  onClick={() =>
                                    setUseGenerated((prev) => ({
                                      ...prev,
                                      [selectedSection.key]: !prev[selectedSection.key],
                                    }))
                                  }
                                />
                              </>
                            )}
                            {discarded[selectedSection.key] && (
                              <Button
                                variant="secondary"
                                size="sm"
                                stretch="auto"
                                label={t("copilot.template_generation.restore")}
                                onClick={() => setDiscarded((prev) => ({ ...prev, [selectedSection.key]: false }))}
                              />
                            )}
                            {(hasDraft(selectedSection) || selectedSection.status === "failed") && (
                              <Button
                                variant="secondary"
                                size="sm"
                                stretch="auto"
                                label={t("copilot.template_generation.regenerate_alt_r")}
                                loading={regenerating === selectedSection.key}
                                onClick={() => void regenerate(selectedSection)}
                              />
                            )}
                          </div>
                        </div>

                        {selectedSection.status === "generating" && (
                          <div className="flex flex-col gap-1 py-1" aria-hidden>
                            <div className="h-2 w-2/3 animate-pulse rounded bg-layer-2" />
                            <div className="h-2 w-1/2 animate-pulse rounded bg-layer-2" />
                            <div className="h-2 w-5/6 animate-pulse rounded bg-layer-2" />
                            <div className="h-2 w-1/3 animate-pulse rounded bg-layer-2" />
                          </div>
                        )}

                        {selectedSection.status === "failed" && (
                          <div className="flex flex-col gap-1">
                            <p className="text-caption-sm-regular text-danger-primary">
                              {t("copilot.template_generation.failed_sentence", {
                                attempts: selectedSection.attempts || 3,
                              })}
                            </p>
                            {selectedSection.error && (
                              <p className="text-caption-sm-regular text-tertiary">{selectedSection.error}</p>
                            )}
                          </div>
                        )}

                        {selectedSection.status === "partial" && selectedSection.error && (
                          <p className="text-caption-sm-regular text-warning-primary">
                            {t("copilot.template_generation.partly_filled")} {selectedSection.error}
                          </p>
                        )}

                        {hasDraft(selectedSection) &&
                          !discarded[selectedSection.key] &&
                          selectedSection.html &&
                          workspaceId && (
                            <RichTextEditor
                              key={selectedSection.key}
                              editable={false}
                              containerClassName="p-0! border-none"
                              editorClassName="p-0!"
                              id={`section-${selectedSection.key}`}
                              initialValue={selectedSection.html}
                              projectId={projectId}
                              workspaceId={workspaceId}
                              workspaceSlug={workspaceSlug}
                            />
                          )}

                        {/* A code-built section with nothing to show says so, never
                            "Done" with an empty pane. */}
                        {hasDraft(selectedSection) &&
                          !discarded[selectedSection.key] &&
                          !selectedSection.html &&
                          selectedSection.source === "collected" && (
                            <p className="text-body-sm-regular text-tertiary">
                              {selectedSection.collector === "checks"
                                ? t("copilot.template_generation.no_flags")
                                : t("copilot.template_generation.nothing_to_show")}
                            </p>
                          )}
                      </div>
                    )}
                  </div>
                </DialogMain>
              )}
            </DialogPanes>

            {stale.length > 0 && (
              <div className="flex flex-col gap-1 border-t border-warning-subtle bg-warning-subtle/30 px-4 py-2">
                <span className="text-caption-sm-regular text-warning-primary">
                  {t("copilot.template_generation.regenerating_left_out_of_date", {
                    heading: staleFrom,
                    sections: stale.map((item) => item.heading).join(", "),
                  })}
                </span>
                <div className="flex flex-wrap items-center gap-1.5">
                  <Button
                    variant="secondary"
                    size="sm"
                    stretch="auto"
                    label={t("copilot.template_generation.regenerate_dependants", {
                      count: stale.length,
                      s: stale.length === 1 ? "" : "s",
                    })}
                    loading={cascading}
                    onClick={() => void regenerateDependants()}
                  />
                  <Button
                    variant="secondary"
                    size="sm"
                    stretch="auto"
                    label={t("copilot.template_generation.keep_as_they_are")}
                    onClick={() => setStale([])}
                  />
                </div>
              </div>
            )}

            {/* Footer (pinned): Stop / Accept / Close without accepting. */}
            <DialogActions>
              <DialogInfo>
                {openItems.length > 0 && (
                  <span className="flex items-center gap-1 text-caption-sm-regular text-tertiary">
                    <InfoOutline className="size-4" />
                    {t("copilot.template_generation.open_questions", {
                      count: openItems.length,
                      s: openItems.length === 1 ? "" : "s",
                    })}
                  </span>
                )}
                {flags.length > 0 && (
                  <span className="flex items-center gap-1 text-caption-sm-regular text-warning-primary">
                    <FlagOutline className="size-4" />
                    {t("copilot.template_generation.flags", {
                      count: flags.length,
                      s: flags.length === 1 ? "" : "s",
                    })}
                  </span>
                )}
              </DialogInfo>
              {isRunning && (
                <Button
                  variant="secondary"
                  size="md"
                  stretch="auto"
                  label={t("copilot.template_generation.stop_alt_s")}
                  disabled={stopDisabled}
                  onClick={() => void stop()}
                />
              )}
              {!isRunning && acceptCount > 0 && (
                <Button
                  variant="primary"
                  size="md"
                  stretch="auto"
                  label={t("copilot.template_generation.accept_sections_alt_a", {
                    count: acceptCount,
                    s: acceptCount === 1 ? "" : "s",
                  })}
                  onClick={accept}
                />
              )}
              {!isRunning && (
                <Button
                  variant="secondary"
                  size="md"
                  stretch="auto"
                  label={t("copilot.template_generation.dismiss")}
                  onClick={dismiss}
                />
              )}
              <Button
                variant="secondary"
                size="md"
                stretch="auto"
                label={t("copilot.template_generation.close_without_accepting")}
                onClick={onClose}
              />
            </DialogActions>
          </>
        )}

        {error && run && <p className="px-4 py-2 text-caption-sm-regular text-danger-primary">{error}</p>}
      </DialogContent>

      {/* "Close without accepting?" — shown when a finished run is dismissed by
          Esc or the header close, so nothing is discarded silently. */}
      <Dialog open={confirmClose} onOpenChange={(open) => setConfirmClose(open)}>
        <DialogContent size="sm">
          <DialogMain>
            <DialogHeader>
              <DialogHeading>
                <DialogTitle>{t("copilot.template_generation.close_without_accepting_title")}</DialogTitle>
              </DialogHeading>
            </DialogHeader>
            <div className="flex flex-col gap-3 px-4 pb-4">
              <p className="text-body-sm-regular text-tertiary">
                {t("copilot.template_generation.close_without_accepting_body")}
              </p>
              <div className="flex items-center gap-2">
                <Button
                  variant="secondary"
                  size="md"
                  stretch="auto"
                  label={t("copilot.template_generation.keep_window_open")}
                  onClick={() => setConfirmClose(false)}
                />
                <Button
                  variant="danger"
                  size="md"
                  stretch="auto"
                  label={t("copilot.template_generation.close_without_accepting")}
                  onClick={() => {
                    setConfirmClose(false);
                    onClose();
                  }}
                />
              </div>
            </div>
          </DialogMain>
        </DialogContent>
      </Dialog>
    </Dialog>
  );
});
