/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { Link } from "react-router";
// plane imports
import { useTranslation } from "@plane/i18n";
import { Button } from "@makeplane/propel/components/button";
import { Menu, MenuContent, MenuItem, MenuTrigger } from "@makeplane/propel/components/menu";
import {
  AiStar1Outline,
  AtOutline,
  AttachOutline,
  ChevronLeftOutline,
  CloseOutline,
  CopyOutline,
  DeleteOutline,
  DownloadOutline,
  EditOutline,
  HistoryOutline,
  InboxOutline,
  LeftSidePaneOutline,
  MinusOutline,
  MoreHorizontalOutline,
  PictureInPictureOutline,
  PinFilled,
  PinOutline,
  RefreshOutline,
  ReloadOutline,
  RightSidePaneOutline,
  SearchOutline,
  SettingsOutline,
  ThumbsDownFilled,
  ThumbsDownOutline,
  ThumbsUpFilled,
  ThumbsUpOutline,
} from "@makeplane/propel/icons";
// spark
import { MascotSettings } from "./spark-mascot/mascot-settings";
import { resetMascotConfig, updateMascotConfig, useMascotConfig } from "./spark-mascot/mascot-settings.store";
import { EUserPermissions, EUserPermissionsLevel } from "@plane/constants";
import { cn, renderFormattedDate } from "@plane/utils";
import { AICopilotService } from "@plane/services";
import {
  EIssuesStoreType,
  type TAICopilotSuggestionInbox,
  type TAICopilotToolResult,
  type TCopilotAttachment,
} from "@plane/types";
// hooks
import { useAIStatus } from "@/hooks/use-ai-status";
import { BUILD_LABEL } from "@/app/build-info";
import { useCopilot } from "@/hooks/store/use-copilot";
import type { TReasoningDisplay, TCopilotTurnPart } from "@/store/copilot.store";
import { useCopilotContextStore } from "@/hooks/store/use-copilot-context";
import { useIssues } from "@/hooks/store/use-issues";
import { useProject } from "@/hooks/store/use-project";
import { useRouterParams } from "@/hooks/store/use-router-params";
import { useUserPermissions } from "@/hooks/store/user";
import { downloadText } from "@/components/issues/description/export-document";

import { CopilotActions } from "./copilot-actions";
import { CopilotComposer } from "./composer/copilot-composer";
import { useCopilotComposerEnabled } from "./composer/composer-setting";
import { mentionToContextItem, type TCopilotMention } from "./composer/mentions";
import { CopilotLiveRegion } from "./copilot-live-region";
import { CopilotMarkdown } from "./copilot-markdown";
import { CopilotLauncher } from "./copilot-launcher";
import { CopilotModelPicker } from "./copilot-model-picker";
import { CopilotSuggestionInbox } from "./copilot-suggestion-inbox";
import { type TCopilotAnswerWorkItem } from "./copilot-answer";
import { CopilotAnswer, CopilotReadResultSummary } from "./copilot-answer-view";
import { CopilotAnswerActions } from "./copilot-answer-actions";
import { copilotSuggestions } from "./copilot-suggestions";
import { useFloatingWindowGeometry } from "./window-geometry";
import { useHeaderFold, type THeaderAction } from "./use-header-fold";
import type { TCopilotContextChip } from "@/store/copilot-context.store";
import { mergeScreenContext } from "@/store/copilot-context.store";
import { documentSchemaStore } from "@/store/document-schema.store";
import { lookupLabel } from "@/store/copilot-tool-labels";

type Props = {
  workspaceSlug: string;
};

/**
 * Run a header action without also starting a floating-window drag: the header
 * is the drag handle, so a click on one of its icons must stop there.
 */
function act(run: () => void) {
  return (event: React.MouseEvent) => {
    event.stopPropagation();
    run();
  };
}

/** Under this viewport width the Copilot opens full screen (not a window). */
/** The translation function the copilot components pass around (from ``useTranslation``). */
type TTranslator = (key: string, params?: Record<string, unknown>) => string;

/** A "Thinking…" line with elapsed time, shown while a turn works. */
function ThinkingLine(props: { startedAt: number }) {
  const { t } = useTranslation();
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);
  const seconds = Math.max(0, Math.floor((now - props.startedAt) / 1000));
  const label = seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
  return (
    <span className="flex items-center gap-1.5 text-caption-sm-regular text-tertiary">
      <span aria-hidden className="inline-block size-1.5 animate-pulse rounded-full bg-accent-primary" />
      {t("copilot.thinking")} <span className="tabular-nums">{label}</span>
    </span>
  );
}

/**
 * One block of a turn's timeline: either a contiguous run of steps or one
 * thought. The panel groups consecutive parts of the same kind so thinking reads
 * as one streamed paragraph and a burst of reads collapses to "Read 6 things".
 */
type TCopilotTimelineBlock = {
  id: string;
  kind: "thought" | "step";
  parts: TCopilotTurnPart[];
};

/** Collapse consecutive parts into blocks: a thought run and step runs. */
function timelineBlocks(parts: TCopilotTurnPart[]): TCopilotTimelineBlock[] {
  const blocks: TCopilotTimelineBlock[] = [];
  for (const part of parts) {
    // Plumbing steps are for the debug view, never the visible timeline.
    if (part.internal) continue;
    const last = blocks[blocks.length - 1];
    if (last && last.kind === part.kind && part.kind === "step") {
      last.parts.push(part);
      continue;
    }
    blocks.push({ id: part.id, kind: part.kind, parts: [part] });
  }
  return blocks;
}

/**
 * The collapsed label for a run of steps: a shared verb and a count ("Listed 3
 * things"), or the short list when there are only a couple of distinct targets
 * ("Listing projects, modules"). Never the first step's caption alone, which
 * would misread a group of three different reads as just one.
 */
function stepGroupLabel(t: TTranslator, parts: TCopilotTurnPart[]): string {
  // The leading verb of each caption is its action ("Listing", "Reading").
  const verbs = [...new Set(parts.map((part) => (part.text.trim().split(/\s+/)[0] || "").toLowerCase()))].filter(
    Boolean
  );
  if (parts.length === 1) return parts[0].text;
  // Two distinct targets are short enough to name; more fold into a count.
  if (parts.length <= 2 && verbs.length > 1) {
    return parts.map((part) => part.text.trim()).join(", ");
  }
  const verb = verbs.length === 1 ? verbs[0].replace(/^./, (c) => c.toUpperCase()) : "";
  const count = parts.length;
  return verb && verbs.length === 1
    ? t("copilot.group_with_verb", { verb, count })
    : t("copilot.step_group", { count });
}

/**
 * The turn's work, as one ordered timeline: thought, steps, thought, steps —
 * never regrouped by kind. Three visual forms:
 *
 *  - a thought is muted, smaller, with a thin left rule and a "thinking" mark;
 *  - a step is one compact row (an icon, the caption, a state mark);
 *  - the answer (rendered by the caller, not here) is the only full prose.
 *
 * While a turn streams the current block stays expanded and earlier ones
 * collapse to one line; once it settles the whole section collapses into one
 * "Worked for Ns" summary above the answer. ``display`` is the per-user default.
 */
function CopilotTimeline(props: {
  turn: { state: string; parts?: TCopilotTurnPart[]; startedAt?: number; durationSeconds?: number };
  display: TReasoningDisplay;
  workspaceSlug: string;
  projectId: string | undefined;
}) {
  const { t } = useTranslation();
  const { workspaceSlug, projectId } = props;
  const parts = props.turn.parts ?? [];
  const running = props.turn.state === "streaming";

  // One block per contiguous stretch; a fresh thought after steps is its own.
  const blocks = timelineBlocks(parts);
  const thoughts = blocks.filter((block) => block.kind === "thought").length;
  const steps = blocks.reduce((n, block) => n + (block.kind === "step" ? block.parts.length : 0), 0);

  // The whole work collapses once the turn settles; while it runs only the
  // already-finished blocks collapse, leaving the current one open.
  const [workOpen, setWorkOpen] = useState(props.display === "expanded" || running);
  useEffect(() => {
    // While the turn runs the whole section stays open (the live block is always
    // shown via ``isLive`` in the render); once it settles, fold the section to
    // the summary line and close every block, unless the person asked for it
    // always expanded.
    if (running) setWorkOpen(true);
    else if (props.display !== "expanded") {
      setWorkOpen(false);
      setOpenBlocks({});
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [running, props.display]);

  // Per-block open state, so a step group opens independently of the whole.
  const [openBlocks, setOpenBlocks] = useState<Record<string, boolean>>(() => {
    const o: Record<string, boolean> = {};
    blocks.forEach((block, index) => {
      o[block.id] = props.display === "expanded" || (running && index === blocks.length - 1);
    });
    return o;
  });

  if (parts.length === 0 || props.display === "hidden") return null;

  // Settled work shows how long it took; a streaming turn has no finished time.
  // The server's stored duration wins on a reload (so it reads the same as when
  // the turn finished); while streaming it is the client's live wall-clock.
  const elapsed =
    props.turn.durationSeconds ||
    (props.turn.startedAt ? Math.max(1, Math.round((Date.now() - props.turn.startedAt) / 1000)) : 1);
  const summaryLabel = `${t("copilot.worked_for", { seconds: elapsed })} — ${t("copilot.work_summary", {
    thoughts,
    steps,
  })}`;

  const toggleBlock = (id: string) => setOpenBlocks((o) => ({ ...o, [id]: !o[id] }));

  return (
    <div className="mb-2 flex flex-col gap-1" data-testid="copilot-timeline">
      {/* The settled summary line: everything collapses to one row above the answer. */}
      {!running && (
        <button
          type="button"
          onClick={() => setWorkOpen((v) => !v)}
          aria-expanded={workOpen}
          aria-label={workOpen ? t("copilot.hide_timeline") : t("copilot.show_timeline")}
          className="flex w-fit items-center gap-1.5 text-caption-sm-regular text-tertiary transition-colors hover:text-primary"
        >
          <span aria-hidden className="inline-block size-1.5 shrink-0 rounded-full bg-accent-primary" />
          {summaryLabel}
        </button>
      )}
      {workOpen && (
        <ol
          className="flex flex-col gap-0.5"
          role="list"
          onKeyDown={(event) => {
            // Arrow keys move between timeline blocks; Enter/Space already toggle
            // a focused native button.
            if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
            const buttons = Array.from(
              event.currentTarget.querySelectorAll<HTMLButtonElement>("li > button[aria-expanded]")
            );
            const index = buttons.indexOf(document.activeElement as HTMLButtonElement);
            if (index < 0) return;
            const next = event.key === "ArrowDown" ? Math.min(index + 1, buttons.length - 1) : Math.max(index - 1, 0);
            buttons[next]?.focus();
            event.preventDefault();
          }}
        >
          {blocks.map((block, blockIndex) => {
            const isLive = running && blockIndex === blocks.length - 1;
            const open = isLive || openBlocks[block.id];
            if (block.kind === "thought") {
              const part = block.parts[0];
              const finished = !isLive && typeof part.seconds === "number";
              const label = finished ? t("copilot.thought_for", { seconds: part.seconds ?? 0 }) : t("copilot.thinking");
              return (
                <li key={block.id} data-testid="copilot-thought">
                  <button
                    type="button"
                    onClick={() => toggleBlock(block.id)}
                    aria-expanded={open}
                    className="flex w-fit items-center gap-1.5 text-caption-sm-regular text-tertiary transition-colors hover:text-primary"
                  >
                    <span aria-hidden className="inline-block size-1.5 shrink-0 rounded-full bg-accent-primary" />
                    {label}
                  </button>
                  {open && (
                    <p className="border-l-2 border-subtle pl-2 text-caption-sm-regular whitespace-pre-wrap text-secondary motion-safe:transition-all">
                      {part.text}
                    </p>
                  )}
                </li>
              );
            }
            // A run of steps: one compact row when collapsed, one row per step open. The
            // collapsed label names the whole group — a shared verb and a count — not
            // just its first step (a group of "Listing projects, modules, pages"
            // reads "Listed 3 things", never "Listing projects · 3").
            const groupLabel = stepGroupLabel(t, block.parts);
            return (
              <li key={block.id} data-testid="copilot-step">
                <button
                  type="button"
                  onClick={() => toggleBlock(block.id)}
                  aria-expanded={open}
                  className="flex w-fit items-center gap-1.5 text-caption-sm-regular text-tertiary transition-colors hover:text-primary"
                >
                  <span aria-hidden className="mt-0.5 inline-block size-1.5 shrink-0 rounded-full bg-accent-primary" />
                  <span>
                    {block.parts.length > 1
                      ? open
                        ? t("copilot.step_group", { count: block.parts.length })
                        : groupLabel
                      : block.parts[0].text}
                  </span>
                </button>
                {open &&
                  block.parts.map((part) => (
                    <div
                      key={part.id}
                      className="ml-3.5 flex items-start gap-1.5 text-caption-sm-regular text-tertiary"
                    >
                      <span
                        aria-hidden
                        className="mt-1.5 inline-block size-1.5 shrink-0 rounded-full bg-accent-primary"
                      />
                      {part.result ? (
                        <details className="min-w-0" data-testid="copilot-step-detail">
                          <summary className="cursor-pointer">{part.text}</summary>
                          <div className="mt-1 flex flex-col gap-1 border-l-2 border-subtle pl-2">
                            <p className="text-caption-xs-regular text-secondary">
                              {summarizeResult(t, part.tool ?? "", part.result)}
                            </p>
                            <GenerationReviewLink
                              workspaceSlug={workspaceSlug}
                              projectId={projectId}
                              tool={part.tool ?? ""}
                              result={part.result}
                            />
                          </div>
                        </details>
                      ) : (
                        <span>{part.text}</span>
                      )}
                    </div>
                  ))}
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );
}

/** Collapse consecutive paged reads of the same file into one entry, so a
 * document read in 24 pages shows as one "read the file" line, not 24. */
function collapseToolResults(results: TAICopilotToolResult[]): TAICopilotToolResult[] {
  const collapsed: TAICopilotToolResult[] = [];
  for (const result of results) {
    const previous = collapsed[collapsed.length - 1];
    const paged = result.tool === "read_attachment" || result.tool === "vault_read_file";
    const sameFile =
      previous &&
      paged &&
      previous.tool === result.tool &&
      (previous.arguments?.attachment_id ?? previous.arguments?.path) ===
        (result.arguments?.attachment_id ?? result.arguments?.path);
    if (sameFile) {
      // Keep the first entry but count the pages read.
      const count = (previous as { pageCount?: number }).pageCount ?? 1;
      (previous as { pageCount?: number }).pageCount = count + 1;
    } else {
      collapsed.push({ ...result });
    }
  }
  return collapsed;
}

const MOBILE_BREAKPOINT = 820;

// The inbox's own service; the chat itself goes through the copilot store.
const suggestionService = new AICopilotService();
// The export reads the server's saved transcript directly (a plain download),
// rather than anything the panel has painted.
const chatExportService = new AICopilotService();

/** A compact human size, e.g. "1.2 KB". */
function formatBytes(bytes: number): string {
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
  const value = bytes / 1024 ** index;
  return `${value >= 10 || index === 0 ? Math.round(value) : value.toFixed(1)} ${units[index]}`;
}

const COUNT_LABEL_KEYS: Record<string, string> = {
  projects: "copilot.tools.projects_count",
  work_items: "copilot.tools.work_items_count",
  pages: "copilot.tools.pages_count",
  modules: "copilot.tools.modules_count",
  states: "copilot.tools.states_count",
};

/** The template tools whose result carries a generation run to review. */
const GENERATION_TOOLS = new Set([
  "create_document_from_template",
  "fill_empty_sections",
  "regenerate_template_section",
]);

/**
 * An "Open review" link for a Copilot-started generation run. The tool returns
 * the run id and a review target; the link navigates to the target (a work item
 * or page), whose banner opens the generation window on that run.
 */
function GenerationReviewLink(props: {
  workspaceSlug: string;
  projectId: string | undefined;
  tool: string;
  result: Record<string, unknown>;
}) {
  const { workspaceSlug, projectId, tool, result } = props;
  const { t } = useTranslation();
  const generationId = typeof result.generation_id === "string" ? result.generation_id : "";
  const targetId = typeof result.id === "string" ? result.id : "";
  const kind = typeof result.kind === "string" ? result.kind : "";
  if (!generationId || !GENERATION_TOOLS.has(tool) || !targetId || !projectId) return null;
  const entity = kind === "page" ? "pages" : "issues";
  const href = `/${workspaceSlug}/projects/${projectId}/${entity}/${targetId}`;
  return (
    <Link
      to={href}
      className="w-fit text-caption-xs-regular text-accent-primary hover:underline"
      data-testid="copilot-generation-review-link"
    >
      {t("copilot.template_generation.open_review")}
    </Link>
  );
}

/** A short human summary of a read-tool result, e.g. "3 work items". */
function summarizeResult(t: TTranslator, tool: string, result: Record<string, unknown>): string {
  if (result.error) return String(result.error);
  // A paged read of a file: name the file and the section/page being read.
  if (tool === "read_attachment" || tool === "vault_read_file") {
    const name = typeof result.name === "string" ? result.name : "";
    const section = typeof result.section === "string" ? result.section : "";
    const page = typeof result.page === "number" ? t("copilot.tools.page_number", { page: result.page }) : "";
    const parts = [name, section, page].filter(Boolean);
    return parts.length ? parts.join(" · ") : t("copilot.tools.read_the_file");
  }
  if (tool === "extract_document_structure") {
    const modules = Array.isArray(result.modules) ? result.modules.length : 0;
    const tasks = Array.isArray(result.tasks) ? result.tasks.length : 0;
    return t("copilot.tools.modules_and_tasks", { modules, tasks });
  }
  for (const key of ["projects", "work_items", "pages", "modules", "states"]) {
    const value = result[key];
    if (Array.isArray(value)) {
      const labelKey = COUNT_LABEL_KEYS[key];
      return labelKey ? t(labelKey, { count: value.length }) : `${value.length} ${key.replace("_", " ")}`;
    }
  }
  const project = result.project;
  if (typeof project === "object" && project !== null && "name" in project) {
    return t("copilot.tools.context_for_project", { name: String((project as Record<string, unknown>).name) });
  }
  return t("copilot.tools.done");
}

/** The "Now on" divider label for a user turn when its context changed since the
 * previous user message (compared against user turns, not assistant bubbles). */
function dividerLabel(turns: { role: string; contextLabel?: string }[], index: number): string | undefined {
  const turn = turns[index];
  if (turn.role !== "user") return undefined;
  const label = turn.contextLabel;
  if (!label) return undefined;
  for (let i = index - 1; i >= 0; i--) {
    if (turns[i].role === "user") return turns[i].contextLabel === label ? undefined : label;
  }
  return label;
}

/** Subscribe to the 820px mobile breakpoint. */
function useIsMobile(): boolean {
  const [mobile, setMobile] = useState(() =>
    typeof window !== "undefined" ? window.innerWidth < MOBILE_BREAKPOINT : false
  );
  useEffect(() => {
    if (typeof window === "undefined") return;
    const mql = window.matchMedia(`(max-width: ${MOBILE_BREAKPOINT - 1}px)`);
    const onChange = () => setMobile(mql.matches);
    onChange();
    mql.addEventListener("change", onChange);
    return () => mql.removeEventListener("change", onChange);
  }, []);
  return mobile;
}

export const CopilotPanel = observer(function CopilotPanel(props: Props) {
  const { workspaceSlug } = props;
  const { t } = useTranslation();
  const copilot = useCopilot();
  const mascotConfig = useMascotConfig();
  const [mascotSettingsOpen, setMascotSettingsOpen] = useState(false);
  const {
    isOpen,
    setIssueStore,
    setRouteProjectId,
    setRoot,
    toggle,
    mode,
    dockSide,
    dockedWidth,
    setMode,
    setDockSide,
    setDockedWidth,
    minimise,
    loadWindowSettings,
    focusInputOnOpen,
    clearFocusRequest,
    turns,
    isStreaming,
    isApplyingDecision,
    send,
    uploadAttachment,
    addSessionAttachment,
    cancel,
    retry,
    continueTurn,
    rateMessage,
    regenerate,
    editAndResend,
    setTranslator,
    surfaces,
    loadSession,
    newChat,
    listHistory,
    loadMoreHistory,
    openSession,
    renameSession,
    setSessionPinned,
    deleteSession,
    sessions,
    isLoadingHistory,
    isLoadingMoreHistory,
    historyHasMore,
    historySearch,
    isLoadingSession,
    sessionLoadError,
    historyLoadError,
    suggestedPrompt,
    workspaceSlug: loadedFor,
    sessionAttachments,
    sessionDocuments,
    // The saved identity of the chat on screen, for "Copy chat".
    sessionId: currentChatId,
    summaryMessageCount,
    pendingSuggestionCount,
    setSuggestionCount,
    // Bumped on every streamed delta; read here so the answer re-paints per
    // token (``turns`` is observable.ref and a delta mutates in place).
    streamTick,
    reasoningDisplay,
  } = useCopilot();
  const contextStore = useCopilotContextStore();
  const projectStore = useProject();
  // The project issue store, so a card's inline state change updates the app —
  // and so a visual placed from the chat is written through the same store.
  const { issues: projectIssues } = useIssues(EIssuesStoreType.PROJECT);
  useEffect(() => {
    setIssueStore(projectIssues);
    return () => setIssueStore(null);
  }, [projectIssues, setIssueStore]);
  // The copilot store is a singleton, so tell it which instance is live: a save
  // queued by a replaced one then reads this one's session version.
  useEffect(() => {
    setRoot({ copilot });
  }, [copilot, setRoot]);
  // A page a Place saved is opened from the notice: the route knows its project.
  const routeProjectId = useRouterParams().projectId;
  useEffect(() => {
    setRouteProjectId(() => routeProjectId);
    return () => setRouteProjectId(null);
  }, [routeProjectId, setRouteProjectId]);
  // Project identifiers in this workspace, used to linkify PROJ-12-style
  // mentions in answers. Kept to the current workspace so identifiers from other
  // workspaces never become links.
  const projectIdentifiers = useMemo(() => {
    const workspaceIds = new Set(projectStore.workspaceProjectIds ?? []);
    return Object.values(projectStore.projectMap)
      .filter((project) => workspaceIds.has(project.id))
      .map((project) => project.identifier)
      .filter((identifier): identifier is string => typeof identifier === "string" && identifier.length > 0);
  }, [projectStore.projectMap, projectStore.workspaceProjectIds]);
  const [input, setInput] = useState("");
  // Files dropped into the chat, uploaded and referenced by attachment id.
  const [attachments, setAttachments] = useState<TCopilotAttachment[]>([]);
  // A stored document the user opened with its View action, or null when closed.
  const [openDocumentId, setOpenDocumentId] = useState<string | null>(null);
  // The document whose side pane is open, resolved from the open id so a list
  // that refreshes (a document parked later) re-resolves cleanly.
  const openDocument = useMemo(
    () => sessionDocuments.find((doc) => doc.id === openDocumentId) ?? null,
    [sessionDocuments, openDocumentId]
  );
  // The outline section the turn is reading right now, derived from the latest
  // document-read step, so the View pane highlights the part being read.
  const activeDocumentSection = useMemo(() => {
    if (!openDocument) return null;
    for (let i = turns.length - 1; i >= 0; i -= 1) {
      const parts = turns[i].parts ?? [];
      for (let j = parts.length - 1; j >= 0; j -= 1) {
        const part = parts[j];
        if (part.kind === "step" && part.documentId === openDocument.id && part.section) {
          return part.section;
        }
      }
    }
    return null;
  }, [openDocument, turns]);
  // Entities the user @-mentioned in this message; sent as context layers.
  const [mentions, setMentions] = useState<TCopilotMention[]>([]);
  // The temporary composer feature flag (default ON) until the unified settings model lands.
  const [composerEnabled, setComposerEnabled] = useCopilotComposerEnabled();
  const [attachmentError, setAttachmentError] = useState<string | null>(null);
  const [isUploading, setIsUploading] = useState(false);
  // Which pane the panel shows: the live chat, the past-chats history list, or
  // the agent suggestions inbox.
  const [view, setView] = useState<"chat" | "history" | "suggestions">("chat");
  // The suggestions inbox's last page, and its own loading/error state.
  const [suggestionInbox, setSuggestionInbox] = useState<TAICopilotSuggestionInbox | undefined>(undefined);
  const [isLoadingSuggestions, setIsLoadingSuggestions] = useState(false);
  const [suggestionError, setSuggestionError] = useState<string | null>(null);
  // Whether the "Files in this chat" list is open in the header.
  const [showFiles, setShowFiles] = useState(false);
  // The history search box (the store's ``historySearch`` is what was searched).
  const [historyQuery, setHistoryQuery] = useState("");
  // The past chat being renamed in place, its draft, and the one awaiting a
  // delete confirmation (deleting is permanent, so it is never one click).
  const [renaming, setRenaming] = useState<{ id: string; value: string } | null>(null);
  const renameInputRef = useRef<HTMLInputElement>(null);
  const [confirmingDelete, setConfirmingDelete] = useState<string | null>(null);
  // The assistant turn whose Copy just confirmed, cleared after a moment.
  const [copiedTurnId, setCopiedTurnId] = useState<string | null>(null);
  // The whole chat's export: which chat is being fetched, and the one whose
  // "Copied" / "Downloaded" confirmation is showing (cleared after a moment).
  const [exportingChatId, setExportingChatId] = useState<string | null>(null);
  const [exportedChat, setExportedChat] = useState<{ id: string; how: "copied" | "downloaded" } | null>(null);
  // The user message being edited; ``confirming`` asks before the thread tail is dropped.
  const [editingTurn, setEditingTurn] = useState<{
    turnId: string;
    original: string;
    value: string;
    confirming: boolean;
  } | null>(null);
  // Subscribes this observer to the stream itself: every delta bumps the tick
  // and the transcript re-renders, which is what makes the answer grow live.
  void streamTick;
  const scrollRef = useRef<HTMLDivElement>(null);
  // True while the user is at (or near) the bottom of the transcript. Scrolling
  // up clears it so streaming content stops yanking the view; scrolling back to
  // the bottom re-arms it. Reset whenever the transcript is replaced (a new turn
  // or a newly opened session) so fresh content is always followed.
  const stickToBottom = useRef(true);
  const lastTurnsRef = useRef(turns);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const panelRef = useRef<HTMLElement>(null);
  const headerRef = useRef<HTMLDivElement>(null);
  const launcherRef = useRef<HTMLButtonElement>(null);
  const isMobile = useIsMobile();

  // Floating-window geometry (device-local, persisted separately).
  const floating = useFloatingWindowGeometry();

  // Guests (workspace viewers) must never see the copilot: every copilot
  // endpoint requires ADMIN/MEMBER, so the button is hidden entirely rather
  // than mounting a chat that would only error when they send.
  const { allowPermissions } = useUserPermissions();
  const isCopilotMember = allowPermissions(
    [EUserPermissions.ADMIN, EUserPermissions.MEMBER],
    EUserPermissionsLevel.WORKSPACE,
    workspaceSlug
  );
  const isCopilotAdmin = allowPermissions([EUserPermissions.ADMIN], EUserPermissionsLevel.WORKSPACE, workspaceSlug);
  // The copilot runs only on the user's own provider, so the panel preflights
  // on this instead of erroring mid-chat after the user has typed a question.
  const { isLoading: isProviderStatusLoading, isPersonalProviderConfigured, contextWindow } = useAIStatus();
  const setupRequired = !isProviderStatusLoading && !isPersonalProviderConfigured;

  // The screen context the Copilot would send right now, as removable chips.
  const chips = contextStore.chips;
  // Example prompts for the empty state, contextual to the open entity so the
  // blank chat hints at what the copilot can reach.
  const suggestions = useMemo(() => copilotSuggestions(t, contextStore.payload), [contextStore.payload, t]);
  // Past chats are the archived sessions; the active chat stays in the main view.
  const pastChats = useMemo(() => sessions.filter((session) => session.is_archived), [sessions]);

  // Load the user's window-mode preference once when the panel mounts (per user,
  // carried by the store so the settings page and header stay in sync).
  useEffect(() => {
    void loadWindowSettings();
    // Load exactly once per app session, not per workspace navigation.
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // The follow-up chips are generated as a turn settles, so the store needs the
  // live translator to label them in the user's language.
  useEffect(() => {
    setTranslator(t);
  }, [setTranslator, t]);

  // The home page's agent-suggestion widget opens the panel's inbox directly
  // (its rows are one click into the same list), without a chat round-trip.
  useEffect(() => {
    if (typeof window === "undefined") return;
    const open = () => {
      setView("suggestions");
      void fetchSuggestions();
    };
    window.addEventListener("plane:copilot-open-suggestions", open);
    return () => window.removeEventListener("plane:copilot-open-suggestions", open);
    // ``openSuggestions`` is re-created per render; the listener itself never
    // needs the newest closure because it only flips the view.
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Persisted history is per-workspace; load it when the panel opens for a
  // workspace it has not yet loaded (and reload if the workspace changes).
  useEffect(() => {
    if (isOpen && loadedFor !== workspaceSlug) {
      void loadSession(workspaceSlug);
    }
  }, [isOpen, loadedFor, workspaceSlug, loadSession]);

  // A "Ask copilot about this" entry point injects a ready-made prompt; pick it
  // up into the input when the panel opens and drop it so it does not resurface
  // on later opens.
  useEffect(() => {
    if (suggestedPrompt) {
      setInput(suggestedPrompt);
    }
  }, [suggestedPrompt]);

  // Focus the input only when the user asked to (the Ask-copilot button or the
  // focus-input shortcut). A plain launcher/toggle open never steals focus, so
  // an editor the user is typing in keeps it.
  useEffect(() => {
    if (isOpen && focusInputOnOpen) {
      inputRef.current?.focus();
      clearFocusRequest();
    }
  }, [isOpen, focusInputOnOpen, clearFocusRequest]);

  // Focus returns to the launcher whenever the panel closes, so a keyboard user
  // who closed it (Esc or the Close button) lands back on a known, reachable
  // element instead of wherever the focus happened to be inside the panel.
  const wasOpenRef = useRef(isOpen);
  useEffect(() => {
    const wasOpen = wasOpenRef.current;
    wasOpenRef.current = isOpen;
    if (wasOpen && !isOpen) launcherRef.current?.focus();
  }, [isOpen]);

  // Esc closes a menu first (bubbling stops there); here it only handles the
  // panel itself, and never closes on a key pressed inside an open menu.
  const handlePanelKeyDown = (e: KeyboardEvent) => {
    if (e.key === "Escape") {
      // Only close if the event target is inside this panel (menus elsewhere
      // stop propagation). Closing never destroys the conversation.
      e.preventDefault();
      toggle(false);
    }
  };

  // Mod+Shift+M opens the model picker, wherever focus is while the panel is
  // open (a global listener, not the panel's own keydown, which only fires when
  // focus is inside the panel).
  useEffect(() => {
    if (!isOpen || typeof window === "undefined") return;
    const onKeyDown = (e: globalThis.KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.shiftKey && e.key.toLowerCase() === "m") {
        e.preventDefault();
        window.dispatchEvent(new Event("plane:copilot-open-model-picker"));
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isOpen]);

  // Follow the stream unless the user has scrolled up to read something. Runs on
  // every render (text deltas mutate turn content in place, so a dependency on
  // ``turns`` would not re-fire) and scrolls synchronously before paint.
  useLayoutEffect(() => {
    if (lastTurnsRef.current !== turns) {
      lastTurnsRef.current = turns;
      stickToBottom.current = true;
    }
    const element = scrollRef.current;
    if (!element || !stickToBottom.current) return;
    element.scrollTo({ top: element.scrollHeight });
  });

  // A manual scroll decides whether the stream keeps following: scrolling up
  // pauses the follow, scrolling back to the bottom resumes it.
  const handleScroll = () => {
    const element = scrollRef.current;
    if (!element) return;
    const nearBottom = element.scrollHeight - element.scrollTop - element.clientHeight < 120;
    stickToBottom.current = nearBottom;
  };

  const handleSend = async () => {
    const value = input.trim();
    if ((!value && attachments.length === 0) || isStreaming) return;
    setInput("");
    const contextPayload = {
      ...contextStore.payload,
      // @-mentions ride along as context layers, most-specific-first; the live
      // screen layers stay for anything already on screen.
      screen: mergeScreenContext(contextStore.payload.screen, mentions.map(mentionToContextItem)),
      attachments: attachments.map((attachment) => ({
        id: attachment.attachment_id,
        name: attachment.name,
        type: attachment.type,
        size: attachment.size,
        characters: attachment.characters,
      })),
    };
    contextStore.clearRemoved();
    contextStore.clearTextSelection();
    // A draft that was sent here from an editor ("Run in background") travels as
    // its own context layer and is done with once this message goes.
    contextStore.clearWritingSurface();
    setAttachments([]);
    setMentions([]);
    setAttachmentError(null);
    await send(workspaceSlug, value, contextPayload);
  };

  const uploadFiles = async (files: File[]) => {
    setAttachmentError(null);
    setIsUploading(true);
    const results = await Promise.allSettled(files.map((file) => uploadAttachment(workspaceSlug, file)));
    const uploaded: TCopilotAttachment[] = [];
    for (const result of results) {
      if (result.status === "fulfilled") {
        uploaded.push(result.value);
        // Show it in "Files in this chat" immediately, not after a reload.
        addSessionAttachment(result.value);
      } else {
        const caught = result.reason;
        setAttachmentError(
          typeof caught === "object" && caught && "error" in caught
            ? String((caught as { error: unknown }).error)
            : t("copilot.panel.file_upload_failed")
        );
      }
    }
    setAttachments((prev) => [...prev, ...uploaded]);
    setIsUploading(false);
  };

  const removeAttachment = (attachmentId: string) => {
    setAttachments((prev) => prev.filter((attachment) => attachment.attachment_id !== attachmentId));
  };

  const applySuggestion = (suggestion: string) => {
    setInput(suggestion);
    inputRef.current?.focus();
  };

  /** A follow-up chip sends its prompt at once, so a suggestion is one tap. */
  const sendFollowUp = async (suggestion: string) => {
    if (isStreaming || isApplyingDecision) return;
    setInput("");
    await send(workspaceSlug, suggestion, contextStore.payload);
  };

  /** Copy an answer to the clipboard, confirming with a brief "Copied". */
  const copyAnswer = async (turnId: string, text: string) => {
    try {
      await navigator.clipboard?.writeText(text);
      setCopiedTurnId(turnId);
    } catch {
      // Clipboard blocked (insecure context or denied): leave the UI unchanged.
    }
  };

  /**
   * Copy a whole chat to the clipboard so it can be pasted into another
   * assistant. The transcript comes from the server (messages, tool calls,
   * approval decisions, results, failures), not the painted turns. When the
   * clipboard is unavailable (insecure context or denied), the same Markdown is
   * downloaded instead, so the export never silently does nothing.
   */
  const copyChat = async (chatId: string) => {
    if (exportingChatId) return;
    setExportingChatId(chatId);
    try {
      const transcript = await chatExportService.exportCopilotSession(workspaceSlug, chatId);
      try {
        await navigator.clipboard.writeText(transcript);
        setExportedChat({ id: chatId, how: "copied" });
      } catch {
        downloadText({ filename: `copilot-chat-${chatId}.md`, text: transcript, mime: "text/markdown" });
        setExportedChat({ id: chatId, how: "downloaded" });
      }
    } catch {
      // The chat could not be read (deleted elsewhere, or the network dropped):
      // leave the UI unchanged rather than confirming something that did not happen.
    } finally {
      setExportingChatId(null);
    }
  };

  /** Download a whole chat as a `.md` file, for attaching to a bug report. */
  const exportChat = async (chatId: string) => {
    if (exportingChatId) return;
    setExportingChatId(chatId);
    try {
      const transcript = await chatExportService.exportCopilotSession(workspaceSlug, chatId);
      downloadText({ filename: `copilot-chat-${chatId}.md`, text: transcript, mime: "text/markdown" });
      setExportedChat({ id: chatId, how: "downloaded" });
    } catch {
      // Same as Copy: no confirmation for something that did not happen.
    } finally {
      setExportingChatId(null);
    }
  };

  /**
   * Change a work item's state straight from its answer card. Uses the project
   * issue store so every list on screen refreshes at once, not just the card.
   */
  const changeWorkItemState = async (item: TCopilotAnswerWorkItem, stateId: string) => {
    if (!item.projectId) return;
    await projectIssues.updateIssue(workspaceSlug, item.projectId, item.id, { state_id: stateId });
  };

  /** Drop the "Copied" confirmation a moment after it was shown. */
  useEffect(() => {
    if (!copiedTurnId) return;
    const timer = setTimeout(() => setCopiedTurnId(null), 1500);
    return () => clearTimeout(timer);
  }, [copiedTurnId]);

  /** Drop the chat export confirmation a moment after it was shown. */
  useEffect(() => {
    if (!exportedChat) return;
    const timer = setTimeout(() => setExportedChat(null), 2000);
    return () => clearTimeout(timer);
  }, [exportedChat]);

  /** Everything after this user message will go; the panel asks first. */
  const confirmEdit = () => {
    const edit = editingTurn;
    if (!edit) return;
    if (edit.value.trim() === edit.original) {
      // Nothing changed: just close the editor, do not rewrite history.
      setEditingTurn(null);
      return;
    }
    setEditingTurn({ ...edit, confirming: true });
  };

  const submitEdit = async () => {
    const edit = editingTurn;
    if (!edit || !edit.confirming || !edit.value.trim()) return;
    setEditingTurn(null);
    await editAndResend(workspaceSlug, edit.turnId, edit.value);
  };

  const handleRemoveChip = (chip: TCopilotContextChip) => contextStore.removeItem(chip.key);
  const handleTogglePin = (chip: TCopilotContextChip) =>
    chip.pinned ? contextStore.unpinItem(chip.key) : contextStore.pinItem(chip.key);

  const handleNewChat = async () => {
    setInput("");
    setAttachments([]);
    setMentions([]);
    setAttachmentError(null);
    setView("chat");
    await newChat(workspaceSlug);
    void listHistory(workspaceSlug);
  };

  // Switching away from the history pane (back to the chat) drops its search,
  // so reopening it shows the plain list rather than the last search.
  const closeHistory = () => {
    setView("chat");
    setHistoryQuery("");
  };

  // The suggestions inbox: agent runs post here while the panel is closed, so
  // opening it always asks the server for the current list and badge count.
  const openSuggestions = () => {
    setView("suggestions");
    void fetchSuggestions();
  };

  const closeSuggestions = () => setView("chat");

  /**
   * Load the inbox (and keep the launcher/inbox badge in step). Logged-out
   * races land on the stale list rather than an error, so a closed panel never
   * surfaces a toast.
   */
  const fetchSuggestions = async () => {
    setIsLoadingSuggestions(true);
    try {
      const data = await suggestionService.getCopilotSuggestions(workspaceSlug, { status: "all", page_size: 50 });
      setSuggestionInbox(data);
      setSuggestionError(null);
      setSuggestionCount(data?.count?.total ?? 0);
    } catch {
      setSuggestionError(t("copilot.inbox.error_load"));
    } finally {
      setIsLoadingSuggestions(false);
    }
  };

  const handleOpenHistory = () => {
    setView("history");
    setHistoryQuery("");
    setRenaming(null);
    setConfirmingDelete(null);
    void listHistory(workspaceSlug);
  };

  const handleOpenPastChat = async (sessionId: string) => {
    setInput("");
    setMentions([]);
    setView("chat");
    await openSession(workspaceSlug, sessionId);
  };

  // Searching runs on the server (title and every message), so it is debounced
  // rather than fired on each keystroke; a cleared box re-reads the plain list.
  useEffect(() => {
    if (view !== "history") return;
    const term = historyQuery.trim();
    if (term === historySearch) return;
    const timer = setTimeout(() => void listHistory(workspaceSlug, term), 250);
    return () => clearTimeout(timer);
  }, [historyQuery, historySearch, listHistory, view, workspaceSlug]);

  // Put the cursor in the rename box as it opens, and select the old title so
  // typing replaces it.
  const renamingId = renaming?.id;
  useEffect(() => {
    if (renamingId) {
      renameInputRef.current?.focus();
      renameInputRef.current?.select();
    }
  }, [renamingId]);

  const handleSaveRename = async () => {
    const rename = renaming;
    if (!rename) return;
    setRenaming(null);
    const title = rename.value.trim();
    // Nothing changed (or the box was emptied back to the automatic title).
    const current = pastChats.find((session) => session.id === rename.id)?.title ?? "";
    if (title === current) return;
    await renameSession(workspaceSlug, rename.id, title);
  };

  const handleDeleteChat = async (sessionId: string) => {
    setConfirmingDelete(null);
    setRenaming((rename) => (rename?.id === sessionId ? null : rename));
    await deleteSession(workspaceSlug, sessionId);
  };

  // Infinite scroll: the next page loads when the end of the list is reached.
  // Observing a sentinel (instead of the scroll listener the transcript uses)
  // keeps this working however short the pages are.
  const historySentinelRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const sentinel = historySentinelRef.current;
    if (view !== "history" || !sentinel || !historyHasMore || isLoadingMoreHistory) return;
    const loader = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) void loadMoreHistory(workspaceSlug);
      },
      { root: scrollRef.current, rootMargin: "120px" }
    );
    loader.observe(sentinel);
    return () => loader.disconnect();
  }, [view, historyHasMore, isLoadingMoreHistory, loadMoreHistory, workspaceSlug, pastChats.length]);

  // Floating-window drag: pointer events on the header move the window, never
  // on child buttons.
  const drag = useRef<{ pointerId: number; startX: number; startY: number; originX: number; originY: number } | null>(
    null
  );
  const startWindowDrag = (e: PointerEvent<HTMLDivElement>) => {
    // Ignore drags that began on a button (so controls remain clickable).
    if ((e.target as HTMLElement).closest("button")) return;
    drag.current = {
      pointerId: e.pointerId,
      startX: e.clientX,
      startY: e.clientY,
      originX: floating.rect.x,
      originY: floating.rect.y,
    };
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
  };
  const moveWindowDrag = (e: PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (!d || d.pointerId !== e.pointerId) return;
    floating.setRect({
      ...floating.rect,
      x: d.originX + (e.clientX - d.startX),
      y: d.originY + (e.clientY - d.startY),
    });
  };
  const endWindowDrag = (e: PointerEvent<HTMLDivElement>) => {
    if (drag.current?.pointerId !== e.pointerId) return;
    drag.current = null;
  };

  // Resize via a bottom-right handle (kept simple: one corner handle).
  const resize = useRef<{ pointerId: number; startX: number; startY: number; originW: number; originH: number } | null>(
    null
  );
  const startResize = (e: PointerEvent<HTMLDivElement>) => {
    resize.current = {
      pointerId: e.pointerId,
      startX: e.clientX,
      startY: e.clientY,
      originW: floating.rect.width,
      originH: floating.rect.height,
    };
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
  };
  const moveResize = (e: PointerEvent<HTMLDivElement>) => {
    const r = resize.current;
    if (!r || r.pointerId !== e.pointerId) return;
    floating.setRect({
      ...floating.rect,
      width: r.originW + (e.clientX - r.startX),
      height: r.originH + (e.clientY - r.startY),
    });
  };
  const endResize = (e: PointerEvent<HTMLDivElement>) => {
    if (resize.current?.pointerId !== e.pointerId) return;
    resize.current = null;
  };

  // Docked resize: a vertical handle on the inner edge dragging the width.
  const dockResize = useRef<{ pointerId: number; startX: number; originW: number } | null>(null);
  const startDockResize = (e: PointerEvent<HTMLDivElement>) => {
    dockResize.current = { pointerId: e.pointerId, startX: e.clientX, originW: dockedWidth };
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
  };
  const moveDockResize = (e: PointerEvent<HTMLDivElement>) => {
    const r = dockResize.current;
    if (!r || r.pointerId !== e.pointerId) return;
    const delta = e.clientX - r.startX;
    // On the right edge, dragging left grows the panel (delta is negative).
    const direction = dockSide === "right" ? -1 : 1;
    setDockedWidth(r.originW + delta * direction);
  };
  const endDockResize = (e: PointerEvent<HTMLDivElement>) => {
    if (dockResize.current?.pointerId !== e.pointerId) return;
    dockResize.current = null;
  };

  const toggleMode = async () => {
    await setMode(mode === "floating" ? "docked" : "floating");
  };

  const toggleDockSide = async () => {
    await setDockSide(dockSide === "right" ? "left" : "right");
  };

  // The header's icon actions, in fold order: when the panel is too narrow for all
  // of them, the least-used ones fold into the "more" menu first. The window
  // controls (dock, minimise, close) are not in this list: they never fold.
  const headerActions: THeaderAction[] = [
    ...(mode === "docked" && !isMobile
      ? [
          {
            key: "dock-side",
            label: t("copilot.panel.switch_dock_side"),
            onClick: act(toggleDockSide),
            icon:
              dockSide === "right" ? (
                <LeftSidePaneOutline className="size-4" />
              ) : (
                <RightSidePaneOutline className="size-4" />
              ),
            testId: "copilot-dock-side",
          },
        ]
      : []),
    ...(currentChatId
      ? [
          {
            key: "copy-chat",
            label:
              exportedChat?.id === currentChatId
                ? t(exportedChat.how === "copied" ? "copilot.panel.chat_copied" : "copilot.panel.chat_downloaded")
                : t("copilot.panel.copy_chat"),
            onClick: act(() => void copyChat(currentChatId)),
            disabled: exportingChatId === currentChatId,
            icon: <CopyOutline className="size-4" />,
            testId: "copilot-copy-chat",
          },
        ]
      : []),
    {
      key: "new-chat",
      label: t("copilot.panel.new_chat"),
      onClick: act(() => void handleNewChat()),
      icon: <RefreshOutline className="size-4" />,
    },
    {
      key: "mascot-settings",
      label: t("copilot.panel.mascot_settings"),
      onClick: act(() => setMascotSettingsOpen((open) => !open)),
      active: mascotSettingsOpen,
      icon: <SettingsOutline className="size-4" />,
      testId: "copilot-mascot-settings-toggle",
    },
    {
      key: "files",
      label: t("copilot.panel.files_in_this_chat"),
      onClick: act(() => setShowFiles((value) => !value)),
      active: showFiles,
      icon: <AttachOutline className="size-4" />,
      badge:
        sessionAttachments.length > 0 ? (
          <span className="absolute -top-0.5 -right-0.5 grid size-3.5 place-items-center rounded-full bg-accent-primary text-[8px] font-medium text-white">
            {sessionAttachments.length}
          </span>
        ) : null,
      testId: "copilot-files-toggle",
    },
    {
      key: "history",
      label: t("copilot.panel.chat_history"),
      onClick: act(handleOpenHistory),
      icon: <HistoryOutline className="size-4" />,
    },
    {
      key: "suggestions",
      label: t("copilot.panel.agent_suggestions"),
      onClick: act(openSuggestions),
      icon: <InboxOutline className="size-4" />,
      badge:
        pendingSuggestionCount > 0 ? (
          <span
            className="absolute -top-0.5 -right-0.5 grid min-w-3.5 place-items-center rounded-full bg-danger-primary px-0.5 text-[8px] font-medium text-white"
            data-testid="copilot-suggestions-badge"
          >
            {pendingSuggestionCount}
          </span>
        ) : null,
      testId: "copilot-suggestions-toggle",
    },
  ];

  // Which of the icon actions are folded into the "more" menu, decided by the
  // header's real layout: the browser is asked, after every render and before
  // paint, whether the row still overflows, and one more icon folds (or unfolds)
  // until it fits. The model name shrinks first (it truncates with an ellipsis).
  const foldedKeys = useHeaderFold(
    headerRef,
    headerActions.map((action) => action.key)
  );

  // All hooks above must run unconditionally; the membership gate only decides
  // whether to render anything, never how many hooks run.
  if (!isCopilotMember) return null;

  return (
    <>
      <CopilotLauncher
        launcherRef={launcherRef}
        onOpen={() => toggle(true)}
        onCaptureTextSelection={() => contextStore.captureTextSelection()}
        workspaceSlug={workspaceSlug}
      />

      {isOpen && (
        <aside
          ref={panelRef}
          role="dialog"
          aria-modal={false}
          aria-label={t("copilot.panel.label")}
          onKeyDown={handlePanelKeyDown}
          data-testid="copilot-panel"
          className={cn(
            "shadow-xl fixed z-50 flex flex-col bg-surface-1",
            // Full screen on a phone.
            isMobile ? "inset-0 h-full w-full" : mode === "floating" ? "rounded-lg border border-subtle" : "h-full"
          )}
          style={
            isMobile
              ? undefined
              : mode === "floating"
                ? {
                    left: floating.rect.x,
                    top: floating.rect.y,
                    width: floating.rect.width,
                    height: floating.rect.height,
                  }
                : {
                    width: dockedWidth,
                    top: 0,
                    bottom: 0,
                    left: dockSide === "left" ? 0 : undefined,
                    right: dockSide === "right" ? 0 : undefined,
                  }
          }
        >
          <header
            ref={headerRef}
            onPointerDown={!isMobile && mode === "floating" ? startWindowDrag : undefined}
            onPointerMove={!isMobile && mode === "floating" ? moveWindowDrag : undefined}
            onPointerUp={!isMobile && mode === "floating" ? endWindowDrag : undefined}
            className={cn(
              "flex shrink-0 items-center justify-between border-b border-subtle px-2 py-1.5",
              !isMobile && mode === "floating" && "cursor-move select-none"
            )}
          >
            {view === "suggestions" ? (
              <>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={closeSuggestions}
                    className="grid size-6 place-items-center rounded-sm text-tertiary hover:bg-layer-1"
                    aria-label={t("copilot.panel.back_to_chat")}
                    title={t("copilot.panel.back_to_chat")}
                  >
                    <ChevronLeftOutline className="size-4" />
                  </button>
                  <span className="text-body-sm-medium text-primary">{t("copilot.inbox.title")}</span>
                </div>
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    onClick={minimise}
                    className="grid size-6 place-items-center rounded-sm text-tertiary hover:bg-layer-1"
                    aria-label={t("copilot.panel.minimize_copilot")}
                    title={t("copilot.panel.minimize")}
                  >
                    <MinusOutline className="size-4" />
                  </button>
                  <button
                    type="button"
                    onClick={() => toggle(false)}
                    className="grid size-6 place-items-center rounded-sm text-tertiary hover:bg-layer-1"
                    aria-label={t("copilot.panel.close_copilot")}
                    title={t("copilot.panel.close")}
                  >
                    <CloseOutline className="size-4" />
                  </button>
                </div>
              </>
            ) : view === "history" ? (
              <>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={closeHistory}
                    className="grid size-6 place-items-center rounded-sm text-tertiary hover:bg-layer-1"
                    aria-label={t("copilot.panel.back_to_chat")}
                    title={t("copilot.panel.back_to_chat")}
                  >
                    <ChevronLeftOutline className="size-4" />
                  </button>
                  <span className="text-body-sm-medium text-primary">{t("copilot.panel.history")}</span>
                </div>
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    onClick={minimise}
                    className="grid size-6 place-items-center rounded-sm text-tertiary hover:bg-layer-1"
                    aria-label={t("copilot.panel.minimize_copilot")}
                    title={t("copilot.panel.minimize")}
                  >
                    <MinusOutline className="size-4" />
                  </button>
                  <button
                    type="button"
                    onClick={() => toggle(false)}
                    className="grid size-6 place-items-center rounded-sm text-tertiary hover:bg-layer-1"
                    aria-label={t("copilot.panel.close_copilot")}
                    title={t("copilot.panel.close")}
                  >
                    <CloseOutline className="size-4" />
                  </button>
                </div>
              </>
            ) : (
              <>
                <div className="flex items-center gap-2">
                  <AiStar1Outline className="size-4 shrink-0 text-accent-primary" />
                  <span className="shrink-0 text-body-sm-medium text-primary">{t("copilot.panel.label")}</span>
                  <CopilotModelPicker
                    isStreaming={isStreaming}
                    onStop={cancel}
                    isMobile={isMobile}
                    attachedCharacters={attachments.reduce((sum, a) => sum + (a.characters ?? 0), 0)}
                  />
                </div>
                <div className="flex shrink-0 items-center gap-1" data-testid="copilot-header-actions">
                  {headerActions
                    .filter((action) => !foldedKeys.includes(action.key))
                    .map((action) => (
                      <button
                        key={action.key}
                        type="button"
                        onClick={action.onClick}
                        disabled={action.disabled}
                        className={cn(
                          "relative grid size-6 shrink-0 place-items-center rounded-sm text-tertiary hover:bg-layer-1 disabled:opacity-50",
                          action.active && "bg-layer-1 text-primary"
                        )}
                        aria-label={action.label}
                        title={action.label}
                        data-testid={action.testId}
                      >
                        {action.icon}
                        {action.badge}
                      </button>
                    ))}
                  {foldedKeys.length > 0 && (
                    <Menu>
                      <MenuTrigger
                        render={
                          <button
                            type="button"
                            className="grid size-6 shrink-0 place-items-center rounded-sm text-tertiary hover:bg-layer-1"
                            aria-label={t("copilot.panel.more")}
                            title={t("copilot.panel.more")}
                            data-testid="copilot-header-more"
                          />
                        }
                      >
                        <MoreHorizontalOutline className="size-4" />
                      </MenuTrigger>
                      <MenuContent>
                        {headerActions
                          .filter((action) => foldedKeys.includes(action.key))
                          .map((action) => (
                            <MenuItem
                              key={action.key}
                              label={action.label}
                              disabled={action.disabled}
                              onClick={action.onClick}
                            />
                          ))}
                      </MenuContent>
                    </Menu>
                  )}
                  {/* The window controls never fold: dock (not on a phone, where the
                      Copilot is always full screen), minimise, close. */}
                  {!isMobile && (
                    <button
                      type="button"
                      onClick={() => void toggleMode()}
                      className="grid size-6 shrink-0 place-items-center rounded-sm text-tertiary hover:bg-layer-1"
                      aria-label={
                        mode === "floating" ? t("copilot.panel.dock_the_copilot") : t("copilot.panel.float_the_copilot")
                      }
                      title={
                        mode === "floating" ? t("copilot.panel.dock_side_panel") : t("copilot.panel.floating_window")
                      }
                      data-testid="copilot-mode-toggle"
                    >
                      {mode === "floating" ? (
                        <RightSidePaneOutline className="size-4" />
                      ) : (
                        <PictureInPictureOutline className="size-4" />
                      )}
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={minimise}
                    className="grid size-6 shrink-0 place-items-center rounded-sm text-tertiary hover:bg-layer-1"
                    aria-label={t("copilot.panel.minimize_copilot")}
                    title={t("copilot.panel.minimize")}
                  >
                    <MinusOutline className="size-4" />
                  </button>
                  <button
                    type="button"
                    onClick={() => toggle(false)}
                    className="grid size-6 shrink-0 place-items-center rounded-sm text-tertiary hover:bg-layer-1"
                    aria-label={t("copilot.panel.close_copilot")}
                    title={t("copilot.panel.close")}
                  >
                    <CloseOutline className="size-4" />
                  </button>
                </div>
              </>
            )}
          </header>
          {mascotSettingsOpen && (
            <MascotSettings config={mascotConfig} onChange={updateMascotConfig} onReset={resetMascotConfig} />
          )}

          {showFiles && (
            <div className="shrink-0 border-b border-subtle px-4 py-2" data-testid="copilot-files-list">
              <p className="mb-1 text-caption-sm-medium text-tertiary">{t("copilot.panel.files_in_this_chat")}</p>
              {sessionAttachments.length === 0 ? (
                <p className="text-caption-sm-regular text-tertiary">{t("copilot.panel.no_files_attached_yet")}</p>
              ) : (
                <ul className="flex flex-col gap-1">
                  {sessionAttachments.map((attachment) => (
                    <li
                      key={attachment.id}
                      className="flex items-center gap-1.5 text-caption-sm-regular text-secondary"
                    >
                      <AttachOutline className="size-3.5 shrink-0 text-tertiary" />
                      <span className="min-w-0 truncate">{attachment.name}</span>
                      <span className="shrink-0 text-tertiary">
                        {attachment.characters !== undefined
                          ? t("copilot.panel.char_count", { count: attachment.characters.toLocaleString() })
                          : `${attachment.type ? `${attachment.type} · ` : ""}${formatBytes(attachment.size)}`}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}

          {openDocument && (
            <div
              className="flex max-h-72 shrink-0 flex-col overflow-hidden border-b border-subtle bg-layer-2 px-4 py-3"
              data-testid="copilot-document-pane"
            >
              <div className="mb-2 flex items-center justify-between gap-2">
                <div className="flex min-w-0 items-center gap-1.5">
                  <span className="min-w-0 truncate text-caption-sm-medium text-primary">{openDocument.name}</span>
                  <span className="shrink-0 text-caption-sm-regular text-tertiary">
                    {t("copilot.panel.char_count", { count: openDocument.characters.toLocaleString() })}
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => setOpenDocumentId(null)}
                  className="grid size-6 place-items-center rounded-sm text-tertiary hover:bg-layer-3"
                  aria-label={t("copilot.panel.close")}
                >
                  <CloseOutline className="size-4" />
                </button>
              </div>
              {openDocument.outline.length === 0 ? (
                <p className="text-caption-sm-regular text-tertiary">{t("copilot.panel.no_document_sections")}</p>
              ) : (
                <ol className="flex flex-col gap-0.5 overflow-y-auto">
                  {openDocument.outline.map((section) => {
                    const isActive =
                      activeDocumentSection !== null &&
                      (section.id === activeDocumentSection || section.name === activeDocumentSection);
                    return (
                      <li
                        key={section.id}
                        data-testid="copilot-document-section"
                        data-active={isActive || undefined}
                        className={cn(
                          "flex items-baseline justify-between gap-2 rounded-sm px-1 text-caption-sm-regular text-secondary",
                          isActive && "bg-accent-subtle text-primary"
                        )}
                      >
                        <span className="min-w-0 truncate">
                          <span className="font-mono mr-1.5 text-tertiary">{section.id}</span>
                          {section.name}
                        </span>
                        <span className="shrink-0 text-tertiary">
                          {t("copilot.panel.char_count", { count: section.size.toLocaleString() })}
                        </span>
                      </li>
                    );
                  })}
                </ol>
              )}
            </div>
          )}

          <div
            ref={scrollRef}
            onScroll={handleScroll}
            className="flex min-h-0 grow flex-col gap-4 overflow-y-auto px-4 py-4"
          >
            {view === "suggestions" ? (
              <CopilotSuggestionInbox
                workspaceSlug={workspaceSlug}
                data={suggestionInbox}
                isLoading={isLoadingSuggestions}
                error={suggestionError}
                refresh={() => void fetchSuggestions()}
                onBackToChat={closeSuggestions}
                onResume={() => {
                  // The approval ran through the shared resume path; the inbox
                  // refreshes and the change is in the history screen behind it.
                  void fetchSuggestions();
                }}
              />
            ) : view === "history" ? (
              <div className="flex flex-col gap-1.5" data-testid="copilot-history">
                <div className="flex items-center gap-2 rounded-md border border-subtle bg-layer-1 px-2">
                  <SearchOutline className="size-3.5 shrink-0 text-tertiary" />
                  <input
                    value={historyQuery}
                    onChange={(e) => setHistoryQuery(e.target.value)}
                    placeholder={t("copilot.panel.search_chats")}
                    aria-label={t("copilot.panel.search_chats")}
                    className="h-8 grow bg-transparent text-body-sm-regular text-primary outline-none placeholder:text-tertiary"
                    data-testid="copilot-history-search"
                  />
                  {historyQuery && (
                    <button
                      type="button"
                      onClick={() => setHistoryQuery("")}
                      className="grid size-5 shrink-0 place-items-center rounded-sm text-tertiary hover:bg-layer-2"
                      aria-label={t("copilot.panel.clear_search")}
                      title={t("copilot.panel.clear_search")}
                    >
                      <CloseOutline className="size-3.5" />
                    </button>
                  )}
                </div>
                {isLoadingHistory ? (
                  <p className="text-body-sm-regular text-tertiary">{t("copilot.panel.loading_past_chats")}</p>
                ) : historyLoadError ? (
                  <p className="text-body-sm-regular text-danger-primary">{historyLoadError}</p>
                ) : pastChats.length === 0 ? (
                  <p className="text-body-sm-regular text-tertiary">
                    {historySearch
                      ? t("copilot.panel.no_chats_match", { query: historySearch })
                      : t("copilot.panel.no_past_chats")}
                  </p>
                ) : (
                  pastChats.map((session) => (
                    <div
                      key={session.id}
                      className="group flex flex-col gap-0.5 rounded-md border border-subtle bg-layer-1 px-2 py-2 transition-colors hover:border-accent-strong"
                      data-testid="copilot-history-item"
                    >
                      {renaming?.id === session.id ? (
                        <input
                          ref={renameInputRef}
                          value={renaming.value}
                          onChange={(e) => setRenaming({ id: session.id, value: e.target.value })}
                          onBlur={() => void handleSaveRename()}
                          onKeyDown={(e) => {
                            // Rename is a local text field: Enter saves, Escape
                            // drops the edit, and neither reaches the panel's
                            // own Esc-to-close.
                            if (e.key === "Enter") {
                              e.preventDefault();
                              void handleSaveRename();
                            } else if (e.key === "Escape") {
                              e.preventDefault();
                              e.stopPropagation();
                              setRenaming(null);
                            }
                          }}
                          aria-label={t("copilot.panel.rename_chat")}
                          className="h-6 w-full rounded-sm border border-accent-strong bg-transparent px-1 text-body-sm-medium text-primary outline-none"
                          data-testid="copilot-history-rename-input"
                        />
                      ) : (
                        <div className="flex items-center gap-1">
                          <button
                            type="button"
                            onClick={() => void handleOpenPastChat(session.id)}
                            className="flex min-w-0 grow items-center gap-1.5 text-left"
                          >
                            {session.is_pinned && (
                              <PinFilled className="size-3 shrink-0 text-accent-primary" aria-hidden="true" />
                            )}
                            <span className="truncate text-body-sm-medium text-primary">{session.title}</span>
                          </button>
                          <span className="shrink-0 text-caption-sm-regular text-tertiary">
                            {renderFormattedDate(session.updated_at)}
                          </span>
                        </div>
                      )}
                      {renaming?.id === session.id ? null : (
                        <div className="flex items-center justify-between gap-2">
                          <button
                            type="button"
                            onClick={() => void handleOpenPastChat(session.id)}
                            className="min-w-0 grow truncate text-left text-body-sm-regular text-tertiary"
                          >
                            {session.preview}
                          </button>
                          <div className="flex shrink-0 items-center gap-0.5">
                            <button
                              type="button"
                              onClick={() => void setSessionPinned(workspaceSlug, session.id, !session.is_pinned)}
                              className="grid size-5 place-items-center rounded-sm text-tertiary hover:bg-layer-2 hover:text-primary"
                              aria-label={
                                session.is_pinned
                                  ? t("copilot.panel.unpin_chat", { title: session.title })
                                  : t("copilot.panel.pin_chat", { title: session.title })
                              }
                              title={session.is_pinned ? t("copilot.panel.unpin") : t("copilot.panel.pin")}
                              data-testid="copilot-history-pin"
                            >
                              {session.is_pinned ? <PinFilled className="size-3" /> : <PinOutline className="size-3" />}
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                setConfirmingDelete(null);
                                void copyChat(session.id);
                              }}
                              disabled={exportingChatId === session.id}
                              className={cn(
                                "grid size-5 place-items-center rounded-sm text-tertiary hover:bg-layer-2 hover:text-primary disabled:opacity-50",
                                exportedChat?.id === session.id && "text-accent-primary"
                              )}
                              aria-label={t("copilot.panel.copy_chat_named", { title: session.title })}
                              title={
                                exportedChat?.id === session.id
                                  ? t(
                                      exportedChat.how === "copied"
                                        ? "copilot.panel.chat_copied"
                                        : "copilot.panel.chat_downloaded"
                                    )
                                  : t("copilot.panel.copy_chat")
                              }
                              data-testid="copilot-history-copy"
                            >
                              <CopyOutline className="size-3" />
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                setConfirmingDelete(null);
                                void exportChat(session.id);
                              }}
                              disabled={exportingChatId === session.id}
                              className="grid size-5 place-items-center rounded-sm text-tertiary hover:bg-layer-2 hover:text-primary disabled:opacity-50"
                              aria-label={t("copilot.panel.export_chat_named", { title: session.title })}
                              title={t("copilot.panel.export_chat")}
                              data-testid="copilot-history-export"
                            >
                              <DownloadOutline className="size-3" />
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                setConfirmingDelete(null);
                                setRenaming({ id: session.id, value: session.title });
                              }}
                              className="grid size-5 place-items-center rounded-sm text-tertiary hover:bg-layer-2 hover:text-primary"
                              aria-label={t("copilot.panel.rename_chat")}
                              title={t("copilot.panel.rename")}
                              data-testid="copilot-history-rename"
                            >
                              <EditOutline className="size-3" />
                            </button>
                            <button
                              type="button"
                              onClick={() =>
                                confirmingDelete === session.id
                                  ? void handleDeleteChat(session.id)
                                  : setConfirmingDelete(session.id)
                              }
                              className={cn(
                                "grid h-5 place-items-center rounded-sm text-tertiary hover:bg-layer-2 hover:text-danger-primary",
                                confirmingDelete === session.id ? "w-auto px-1 text-danger-primary" : "w-5"
                              )}
                              aria-label={
                                confirmingDelete === session.id
                                  ? t("copilot.panel.confirm_delete_chat")
                                  : t("copilot.panel.delete_chat", { title: session.title })
                              }
                              title={
                                confirmingDelete === session.id
                                  ? t("copilot.panel.confirm_delete")
                                  : t("copilot.panel.delete")
                              }
                              data-testid="copilot-history-delete"
                            >
                              {confirmingDelete === session.id ? (
                                <span className="text-caption-sm-medium">{t("copilot.panel.confirm_delete")}</span>
                              ) : (
                                <DeleteOutline className="size-3" />
                              )}
                            </button>
                          </div>
                        </div>
                      )}
                    </div>
                  ))
                )}
                {isLoadingMoreHistory && (
                  <p className="text-caption-sm-regular text-tertiary" aria-busy="true">
                    {t("copilot.panel.loading_past_chats")}
                  </p>
                )}
                {historyHasMore && <div ref={historySentinelRef} className="h-1" aria-hidden="true" />}
              </div>
            ) : setupRequired ? (
              <div className="flex grow flex-col items-center justify-center gap-3 py-8 text-center">
                <AiStar1Outline className="size-6 text-accent-primary" />
                <p className="text-body-sm-medium text-primary">{t("copilot.panel.setup_needed_title")}</p>
                <p className="text-body-sm-regular text-tertiary">{t("copilot.panel.setup_needed_body")}</p>
                <Link
                  to="/settings/profile/ai-providers/"
                  className="text-body-sm-medium text-accent-primary hover:underline"
                >
                  {t("copilot.panel.add_ai_provider")}
                </Link>
              </div>
            ) : isLoadingSession ? (
              // While the persisted conversation loads, show skeleton bubbles
              // instead of a blank chat that flickers into content.
              <div className="flex flex-col gap-3" data-testid="copilot-session-skeleton" aria-busy="true">
                <div className="flex justify-end">
                  <div className="h-10 w-2/5 animate-pulse rounded-md bg-layer-2" />
                </div>
                <div className="h-16 w-4/5 animate-pulse rounded-md bg-layer-2" />
                <div className="h-10 w-3/5 animate-pulse rounded-md bg-layer-2" />
              </div>
            ) : sessionLoadError ? (
              <div
                className="flex w-full items-center gap-2 rounded-md border border-danger-strong bg-danger-subtle/50 px-3 py-2"
                data-testid="copilot-session-error"
              >
                <p className="grow text-caption-sm-regular text-danger-primary">{sessionLoadError}</p>
                <Button
                  variant="secondary"
                  size="md"
                  stretch="auto"
                  label={t("copilot.panel.retry")}
                  onClick={() => void loadSession(workspaceSlug)}
                />
              </div>
            ) : (
              <>
                {turns.length === 0 && (
                  <div className="flex flex-col gap-3">
                    <p className="text-body-sm-regular text-tertiary">{t("copilot.panel.empty_state_prompt")}</p>
                    <div className="flex flex-col gap-1.5">
                      {suggestions.map((suggestion) => (
                        <button
                          key={suggestion}
                          type="button"
                          onClick={() => applySuggestion(suggestion)}
                          className="group flex items-center justify-between gap-2 rounded-md border border-subtle bg-layer-1 px-3 py-2 text-left text-body-sm-regular text-secondary transition-colors hover:border-accent-strong hover:text-primary"
                        >
                          <span>{suggestion}</span>
                          <span aria-hidden className="text-tertiary transition-colors group-hover:text-accent-primary">
                            →
                          </span>
                        </button>
                      ))}
                    </div>
                  </div>
                )}

                {summaryMessageCount > 0 && (
                  <div className="flex w-full items-center gap-2 px-1 text-caption-sm-regular text-tertiary">
                    <span className="bg-border h-px grow" />
                    <span>{t("copilot.panel.earlier_messages_summarised")}</span>
                    <span className="bg-border h-px grow" />
                  </div>
                )}

                {turns.map((turn, index) => {
                  const divider = dividerLabel(turns, index);
                  // A "Switched to <model>" divider where the model changed since
                  // the previous assistant turn (derived from the stored models,
                  // so it survives a reload).
                  const modelDivider =
                    turn.role === "assistant" && turn.model
                      ? (() => {
                          for (let i = index - 1; i >= 0; i--) {
                            if (turns[i].role === "assistant") {
                              return turns[i].model !== turn.model ? turn.model : undefined;
                            }
                          }
                          return undefined;
                        })()
                      : undefined;
                  return (
                    <div
                      key={turn.id}
                      className={cn("flex flex-col gap-2", turn.role === "user" ? "items-end" : "items-start")}
                    >
                      {modelDivider && (
                        <div className="flex w-full items-center gap-2 px-1 text-caption-sm-regular text-tertiary">
                          <span className="bg-border h-px grow" />
                          <span data-testid="copilot-model-switch">
                            {t("copilot.panel.switched_to", { model: modelDivider })}
                          </span>
                          <span className="bg-border h-px grow" />
                        </div>
                      )}
                      {divider && (
                        <div className="flex w-full items-center gap-2 px-1 text-caption-sm-regular text-tertiary">
                          <span className="bg-border h-px grow" />
                          <span>{t("copilot.panel.now_on", { label: divider })}</span>
                          <span className="bg-border h-px grow" />
                        </div>
                      )}
                      <div
                        className={cn(
                          "max-w-full rounded-md px-3 py-2 text-body-sm-regular",
                          turn.role === "user" ? "bg-accent-subtle text-primary" : "bg-layer-1 text-primary"
                        )}
                      >
                        {turn.role === "assistant" && (turn.parts ?? []).length > 0 && (
                          <CopilotTimeline
                            turn={turn}
                            display={reasoningDisplay}
                            workspaceSlug={workspaceSlug}
                            projectId={routeProjectId}
                          />
                        )}
                        {isCopilotAdmin &&
                          turn.role === "assistant" &&
                          (turn.parts ?? []).some((part) => part.internal) && (
                            <details className="mb-2 rounded-md border border-subtle bg-layer-1 px-2 py-1.5">
                              <summary className="cursor-pointer text-caption-xs-regular text-tertiary">
                                {t("copilot.panel.internal_steps")}
                              </summary>
                              <pre
                                className="mt-1 overflow-x-auto text-caption-xs-regular break-all whitespace-pre-wrap text-tertiary"
                                data-testid="copilot-internal-steps"
                              >
                                {(turn.parts ?? [])
                                  .filter((part) => part.internal)
                                  .map((part) => part.text)
                                  .join("\n")}
                              </pre>
                            </details>
                          )}
                        {turn.role === "assistant" &&
                          turn.state === "streaming" &&
                          (turn.parts ?? []).length === 0 &&
                          turn.content.trim().length === 0 &&
                          turn.startedAt && <ThinkingLine startedAt={turn.startedAt} />}
                        {turn.role === "assistant" ? (
                          <div className="prose-sm max-w-none [&_code]:rounded [&_code]:bg-layer-2 [&_code]:px-1 [&_ol]:list-decimal [&_ol]:pl-4 [&_td]:border [&_td]:border-subtle [&_td]:px-2 [&_td]:py-1 [&_th]:border [&_th]:border-subtle [&_th]:px-2 [&_th]:py-1 [&_th]:text-secondary [&_ul]:list-disc [&_ul]:pl-4">
                            <CopilotMarkdown
                              content={
                                turn.content ||
                                (turn.state === "streaming" && (turn.parts ?? []).length === 0 ? "…" : "")
                              }
                              workspaceSlug={workspaceSlug}
                              projectIdentifiers={projectIdentifiers}
                              // A visual drawn in the answer places into the work items the
                              // answer read; a reloaded message uses the server's record of
                              // which fences are visuals.
                              results={turn.toolResults}
                              visuals={turn.visuals}
                            />
                          </div>
                        ) : (
                          <span className="whitespace-pre-wrap">{turn.content}</span>
                        )}
                      </div>

                      {turn.role === "user" &&
                        editingTurn?.turnId !== turn.id &&
                        !isStreaming &&
                        !isApplyingDecision && (
                          <button
                            type="button"
                            onClick={() =>
                              setEditingTurn({
                                turnId: turn.id,
                                original: turn.content,
                                value: turn.content,
                                confirming: false,
                              })
                            }
                            aria-label={t("copilot.message_actions.edit_and_resend")}
                            title={t("copilot.message_actions.edit_and_resend")}
                            className="flex items-center gap-1 rounded-md px-1.5 py-0.5 text-caption-sm-regular text-tertiary transition-colors hover:bg-layer-2 hover:text-primary"
                            data-testid="copilot-edit-message"
                          >
                            <EditOutline className="size-3" />
                            {t("copilot.message_actions.edit")}
                          </button>
                        )}

                      {turn.role === "user" && editingTurn?.turnId === turn.id && (
                        <div
                          className="flex w-full flex-col gap-2 rounded-md border border-subtle bg-layer-1 p-2"
                          data-testid="copilot-edit-form"
                        >
                          <textarea
                            value={editingTurn.value}
                            onChange={(e) => setEditingTurn({ ...editingTurn, value: e.target.value })}
                            rows={3}
                            aria-label={t("copilot.message_actions.edit_and_resend")}
                            className="w-full resize-none rounded-sm border border-subtle bg-layer-1 px-2 py-1 text-body-sm-regular text-primary outline-none focus:border-accent-strong"
                          />
                          {editingTurn.confirming ? (
                            <>
                              <p className="text-caption-sm-regular text-tertiary">
                                {t("copilot.message_actions.truncate_warning")}
                              </p>
                              <div className="flex items-center justify-end gap-1.5">
                                <Button
                                  variant="secondary"
                                  size="md"
                                  stretch="auto"
                                  label={t("copilot.message_actions.cancel")}
                                  onClick={() => setEditingTurn(null)}
                                />
                                <Button
                                  variant="primary"
                                  size="md"
                                  stretch="auto"
                                  label={t("copilot.message_actions.delete_and_resend")}
                                  onClick={() => void submitEdit()}
                                  disabled={!editingTurn.value.trim()}
                                  data-testid="copilot-edit-confirm"
                                />
                              </div>
                            </>
                          ) : (
                            <div className="flex items-center justify-end gap-1.5">
                              <Button
                                variant="secondary"
                                size="md"
                                stretch="auto"
                                label={t("copilot.message_actions.cancel")}
                                onClick={() => setEditingTurn(null)}
                              />
                              <Button
                                variant="primary"
                                size="md"
                                stretch="auto"
                                label={t("copilot.message_actions.resend")}
                                onClick={confirmEdit}
                                disabled={!editingTurn.value.trim()}
                                data-testid="copilot-edit-resend"
                              />
                            </div>
                          )}
                        </div>
                      )}

                      {turn.role === "assistant" && turn.state === "complete" && turn.content.trim().length > 0 && (
                        <div className="flex items-center gap-1" data-testid="copilot-message-actions">
                          <button
                            type="button"
                            aria-label={
                              copiedTurnId === turn.id
                                ? t("copilot.message_actions.copied")
                                : t("copilot.message_actions.copy")
                            }
                            title={t("copilot.message_actions.copy")}
                            className="flex size-7 items-center justify-center rounded-md text-tertiary transition-colors hover:bg-layer-2 hover:text-primary"
                            onClick={() => void copyAnswer(turn.id, turn.content)}
                            data-testid="copilot-copy-answer"
                          >
                            <CopyOutline className="size-3.5" />
                          </button>
                          <button
                            type="button"
                            aria-label={t("copilot.message_actions.regenerate")}
                            title={t("copilot.message_actions.regenerate")}
                            className="flex size-7 items-center justify-center rounded-md text-tertiary transition-colors hover:bg-layer-2 hover:text-primary disabled:cursor-not-allowed disabled:opacity-50"
                            onClick={() => void regenerate(workspaceSlug, turn.id)}
                            disabled={isStreaming || isApplyingDecision}
                            data-testid="copilot-regenerate"
                          >
                            <ReloadOutline className="size-3.5" />
                          </button>
                          <button
                            type="button"
                            aria-label={
                              turn.feedback?.rating === "up"
                                ? t("copilot.panel.clear_helpful_rating")
                                : t("copilot.panel.mark_as_helpful")
                            }
                            aria-pressed={turn.feedback?.rating === "up"}
                            className="flex size-7 items-center justify-center rounded-md text-tertiary transition-colors hover:bg-layer-2 hover:text-primary"
                            onClick={() => void rateMessage(workspaceSlug, turn.id, "up")}
                          >
                            {turn.feedback?.rating === "up" ? (
                              <ThumbsUpFilled className="size-3.5 text-accent-primary" />
                            ) : (
                              <ThumbsUpOutline className="size-3.5" />
                            )}
                          </button>
                          <button
                            type="button"
                            aria-label={
                              turn.feedback?.rating === "down"
                                ? t("copilot.panel.clear_not_helpful_rating")
                                : t("copilot.panel.mark_as_not_helpful")
                            }
                            aria-pressed={turn.feedback?.rating === "down"}
                            className="flex size-7 items-center justify-center rounded-md text-tertiary transition-colors hover:bg-layer-2 hover:text-primary"
                            onClick={() => void rateMessage(workspaceSlug, turn.id, "down")}
                          >
                            {turn.feedback?.rating === "down" ? (
                              <ThumbsDownFilled className="size-3.5 text-accent-primary" />
                            ) : (
                              <ThumbsDownOutline className="size-3.5" />
                            )}
                          </button>
                        </div>
                      )}

                      {turn.role === "assistant" && turn.state === "complete" && (turn.followUps?.length ?? 0) > 0 && (
                        <div className="flex flex-wrap items-center gap-1.5" data-testid="copilot-follow-ups">
                          {turn.followUps?.map((followUp) => (
                            <button
                              key={followUp}
                              type="button"
                              onClick={() => void sendFollowUp(followUp)}
                              disabled={isStreaming || isApplyingDecision}
                              className="rounded-full border border-subtle bg-layer-1 px-2.5 py-1 text-caption-sm-regular text-secondary transition-colors hover:border-accent-strong hover:text-primary disabled:cursor-not-allowed disabled:opacity-50"
                            >
                              {followUp}
                            </button>
                          ))}
                        </div>
                      )}

                      {turn.role === "assistant" && turn.state === "error" && (
                        <div className="flex w-full items-center gap-2 rounded-md border border-danger-strong bg-danger-subtle/50 px-3 py-2">
                          <p className="grow text-caption-sm-regular text-danger-primary">
                            {turn.error ?? t("copilot.panel.copilot_could_not_respond")}
                          </p>
                          <Button
                            variant="secondary"
                            size="md"
                            stretch="auto"
                            label={t("copilot.panel.retry")}
                            onClick={() => void retry(workspaceSlug, turn.id)}
                            disabled={isStreaming || isApplyingDecision}
                          />
                        </div>
                      )}

                      {turn.role === "assistant" && turn.budgetExhausted && turn.state === "complete" && (
                        <div className="flex w-full items-center gap-2 rounded-md border border-subtle bg-layer-1/50 px-3 py-2">
                          <p className="grow text-caption-sm-regular text-tertiary">
                            {t("copilot.panel.ran_out_of_steps")}
                          </p>
                          <Button
                            variant="secondary"
                            size="md"
                            stretch="auto"
                            label={t("copilot.panel.continue")}
                            onClick={() => void continueTurn(workspaceSlug, turn.id)}
                            disabled={isStreaming || isApplyingDecision}
                          />
                        </div>
                      )}

                      {turn.role === "assistant" && turn.state === "stopped" && (
                        <div className="flex w-full items-center gap-2 rounded-md border border-subtle bg-layer-1/50 px-3 py-2">
                          <p className="grow text-caption-sm-regular text-tertiary">{t("copilot.panel.stopped")}</p>
                        </div>
                      )}

                      {/* The app-native answer: work-item cards, charts, Sources. */}
                      {turn.role === "assistant" && turn.state === "complete" && (
                        <CopilotAnswer
                          workspaceSlug={workspaceSlug}
                          results={turn.toolResults}
                          surfaces={{ richResults: surfaces.richResults, sources: surfaces.sources }}
                          onChangeWorkItemState={changeWorkItemState}
                        />
                      )}

                      {turn.role === "assistant" && turn.state === "complete" && surfaces.insertIntoPage && (
                        <CopilotAnswerActions
                          workspaceSlug={workspaceSlug}
                          content={turn.content}
                          results={turn.toolResults}
                        />
                      )}

                      {turn.toolResults.length > 0 && (
                        <details className="w-full rounded-md border border-subtle bg-layer-1/50 px-2 py-1.5">
                          <summary className="cursor-pointer text-caption-sm-regular text-tertiary">
                            {t("copilot.panel.looked_up", { count: turn.toolResults.length })}
                          </summary>
                          <ul className="mt-1 flex flex-col gap-1 pl-1">
                            {collapseToolResults(turn.toolResults).map((result) => (
                              <li key={result.id} className="text-caption-sm-regular text-secondary">
                                {lookupLabel(t, result)}:{" "}
                                <span className={cn(result.result.error ? "text-danger-primary" : "text-tertiary")}>
                                  {summarizeResult(t, result.tool, result.result)}
                                  {(result as { pageCount?: number }).pageCount &&
                                  (result as { pageCount?: number }).pageCount! > 1
                                    ? ` (${t("copilot.panel.pages", { count: (result as { pageCount?: number }).pageCount })})`
                                    : ""}
                                </span>
                                <CopilotReadResultSummary
                                  workspaceSlug={workspaceSlug}
                                  tool={result.tool}
                                  result={result.result}
                                  arguments={result.arguments}
                                />
                              </li>
                            ))}
                          </ul>
                        </details>
                      )}

                      {turn.actions.length > 0 && (
                        <CopilotActions workspaceSlug={workspaceSlug} actions={turn.actions} />
                      )}
                    </div>
                  );
                })}
              </>
            )}
          </div>

          {view === "chat" && (
            <div className="border-t border-subtle p-3">
              {setupRequired ? (
                <div className="flex items-center justify-between">
                  <span className="text-caption-sm-regular text-tertiary">
                    {t("copilot.panel.add_provider_to_chat")}
                  </span>
                  <Link
                    to="/settings/profile/ai-providers/"
                    className="text-body-sm-medium text-accent-primary hover:underline"
                  >
                    {t("copilot.panel.open_settings")}
                  </Link>
                </div>
              ) : (
                <>
                  {chips.length > 0 && (
                    <div
                      className="mb-2 flex flex-wrap items-center gap-1.5"
                      data-testid="copilot-context-chips"
                      aria-label={t("copilot.panel.what_copilot_sees")}
                    >
                      {chips.map((chip) => (
                        <span
                          key={chip.key}
                          className="flex items-center gap-1 rounded-full border border-subtle bg-layer-2 py-0.5 pr-1 pl-2 text-caption-sm-regular text-secondary"
                          data-chip-key={chip.key}
                        >
                          <span className="max-w-44 truncate">{chip.title}</span>
                          {chip.snapshotAt !== undefined && (
                            <span className="text-tertiary">
                              {t("copilot.panel.snapshot_from", {
                                time: renderFormattedDate(new Date(chip.snapshotAt).toISOString()),
                              })}
                            </span>
                          )}
                          <button
                            type="button"
                            onClick={() => handleTogglePin(chip)}
                            aria-label={
                              chip.pinned
                                ? t("copilot.panel.unpin", { name: chip.title })
                                : t("copilot.panel.pin", { name: chip.title })
                            }
                            aria-pressed={chip.pinned}
                            className={cn(
                              "grid size-5 place-items-center rounded-full",
                              chip.pinned ? "text-accent-primary" : "text-tertiary hover:text-primary"
                            )}
                          >
                            <PinOutline className="size-3" />
                          </button>
                          <button
                            type="button"
                            onClick={() => handleRemoveChip(chip)}
                            aria-label={t("copilot.panel.remove_from_context", { name: chip.title })}
                            className="grid size-5 place-items-center rounded-full text-tertiary hover:text-danger-primary"
                          >
                            <CloseOutline className="size-3" />
                          </button>
                        </span>
                      ))}
                    </div>
                  )}

                  {isCopilotAdmin && (chips.length > 0 || documentSchemaStore.mismatch) && (
                    <details className="mb-2 rounded-md border border-subtle bg-layer-1 px-2 py-1.5">
                      <summary className="cursor-pointer text-caption-sm-regular text-tertiary">
                        {t("copilot.panel.debug_what_copilot_sees")}
                      </summary>
                      <p className="font-mono mt-1 text-caption-xs-regular text-tertiary" data-testid="build-commit">
                        {BUILD_LABEL}
                      </p>
                      {documentSchemaStore.mismatch && (
                        <p
                          className="mt-1 rounded-sm border border-warning-subtle bg-warning-subtle px-2 py-1 text-caption-xs-regular text-warning-primary"
                          role="alert"
                          data-testid="document-schema-mismatch"
                        >
                          {t("copilot.panel.debug_schema_mismatch", {
                            web: `${documentSchemaStore.web.schema_version} (${documentSchemaStore.web.fingerprint})`,
                            live: documentSchemaStore.live
                              ? `${documentSchemaStore.live.schema_version} (${documentSchemaStore.live.fingerprint})`
                              : "—",
                          })}
                        </p>
                      )}
                      <pre
                        className="font-mono mt-1 overflow-x-auto text-caption-xs-regular break-all whitespace-pre-wrap text-secondary"
                        data-testid="copilot-context-debug"
                      >
                        {JSON.stringify(contextStore.payload, null, 2)}
                      </pre>
                    </details>
                  )}

                  <input
                    ref={fileInputRef}
                    type="file"
                    multiple
                    className="hidden"
                    accept=".md,.markdown,.txt,.html,.htm,.pdf,.docx,.csv,.json,.png,.jpg,.jpeg,.gif,.webp,.svg"
                    onChange={(e) => {
                      const files = e.target.files ? Array.from(e.target.files) : [];
                      if (files.length) void uploadFiles(files);
                      e.target.value = "";
                    }}
                  />

                  {attachments.length > 0 && (
                    <div className="mb-2 flex flex-wrap items-center gap-1.5" data-testid="copilot-attachments">
                      {attachments.map((attachment) => (
                        <span
                          key={attachment.attachment_id}
                          className="flex items-center gap-1 rounded-full border border-subtle bg-layer-2 py-0.5 pr-1 pl-2 text-caption-sm-regular text-secondary"
                        >
                          <span className="max-w-44 truncate">{attachment.name}</span>
                          <button
                            type="button"
                            onClick={() => removeAttachment(attachment.attachment_id)}
                            aria-label={t("copilot.panel.remove_attachment", { name: attachment.name })}
                            className="grid size-5 place-items-center rounded-full text-tertiary hover:text-danger-primary"
                          >
                            <CloseOutline className="size-3" />
                          </button>
                        </span>
                      ))}
                      {isUploading && (
                        <span className="text-caption-sm-regular text-tertiary">{t("copilot.panel.uploading")}</span>
                      )}
                    </div>
                  )}
                  {attachmentError && (
                    <p className="mb-2 text-caption-sm-regular text-danger-primary">{attachmentError}</p>
                  )}

                  {sessionDocuments.length > 0 && (
                    <div className="mb-2 flex flex-wrap items-center gap-1.5" data-testid="copilot-documents">
                      {sessionDocuments.map((doc) => (
                        <span
                          key={doc.id}
                          className="flex items-center gap-1 rounded-full border border-subtle bg-layer-2 py-0.5 pr-1 pl-2 text-caption-sm-regular text-secondary"
                        >
                          <span className="max-w-44 truncate">{doc.name}</span>
                          <span className="shrink-0 text-tertiary">
                            {t("copilot.panel.char_count", { count: doc.characters.toLocaleString() })}
                          </span>
                          <button
                            type="button"
                            onClick={() => setOpenDocumentId(doc.id)}
                            className="rounded-full px-2 py-0.5 text-caption-sm-medium text-accent-primary hover:bg-layer-3"
                            data-testid="copilot-document-view"
                          >
                            {t("copilot.panel.view_document")}
                          </button>
                        </span>
                      ))}
                    </div>
                  )}

                  <CopilotComposer
                    workspaceSlug={workspaceSlug}
                    value={input}
                    onChange={setInput}
                    inputRef={inputRef}
                    mentions={mentions}
                    onAddMention={(mention) =>
                      setMentions((current) =>
                        current.some((item) => item.kind === mention.kind && item.id === mention.id)
                          ? current
                          : [...current, mention]
                      )
                    }
                    onRemoveMention={(key) =>
                      setMentions((current) => current.filter((item) => `${item.kind}:${item.id}` !== key))
                    }
                    enabled={composerEnabled && surfaces.chatSlash}
                    onDropFiles={uploadFiles}
                    onPasteFiles={uploadFiles}
                    contextWindow={contextWindow}
                    onSubmit={() => void handleSend()}
                  />
                  <div className="mt-2 flex items-center justify-between gap-2">
                    <div className="flex items-center gap-0.5">
                      <button
                        type="button"
                        onClick={() => fileInputRef.current?.click()}
                        className="grid size-7 shrink-0 place-items-center rounded-sm text-tertiary hover:bg-layer-1 hover:text-primary"
                        aria-label={t("copilot.panel.attach_a_file")}
                        title={t("copilot.panel.attach_a_file")}
                      >
                        <AttachOutline className="size-4" />
                      </button>
                      {/* The @-mentions and slash-commands switch: hidden when
                          the "At-mentions and slash commands" surface is off,
                          since it would then change nothing. */}
                      {surfaces.chatSlash && (
                        <button
                          type="button"
                          onClick={() => setComposerEnabled(!composerEnabled)}
                          className={cn(
                            "grid size-7 shrink-0 place-items-center rounded-sm",
                            composerEnabled
                              ? "text-accent-primary hover:bg-layer-1"
                              : "text-tertiary hover:bg-layer-1 hover:text-primary"
                          )}
                          aria-label={t("copilot.composer.toggle_label")}
                          title={t("copilot.composer.toggle_label")}
                          aria-pressed={composerEnabled}
                          data-testid="copilot-composer-toggle"
                        >
                          <AtOutline className="size-4" />
                        </button>
                      )}
                    </div>
                    {/* Shrinks (with an ellipsis) before Send or the icons can be pushed out. */}
                    <span className="min-w-0 grow truncate text-caption-sm-regular text-tertiary">
                      {isStreaming || isApplyingDecision
                        ? t("copilot.panel.working")
                        : t("copilot.panel.enter_to_send")}
                    </span>
                    {isStreaming || isApplyingDecision ? (
                      <Button
                        variant="secondary"
                        size="md"
                        stretch="auto"
                        label={t("copilot.panel.stop")}
                        onClick={cancel}
                      />
                    ) : (
                      <Button
                        variant="primary"
                        size="md"
                        stretch="auto"
                        label={t("copilot.panel.send")}
                        onClick={() => void handleSend()}
                        disabled={!input.trim() && attachments.length === 0}
                      />
                    )}
                  </div>
                </>
              )}
            </div>
          )}

          {/* Resize handles: bottom-right corner for floating, inner edge for docked. */}
          {!isMobile && mode === "floating" && (
            <div
              aria-hidden
              onPointerDown={startResize}
              onPointerMove={moveResize}
              onPointerUp={endResize}
              className="absolute right-0 bottom-0 size-4 cursor-nwse-resize"
              data-testid="copilot-resize-handle"
            />
          )}
          {!isMobile && mode === "docked" && (
            <div
              aria-hidden
              onPointerDown={startDockResize}
              onPointerMove={moveDockResize}
              onPointerUp={endDockResize}
              className={cn(
                "absolute top-0 bottom-0 w-1.5 cursor-col-resize",
                dockSide === "right" ? "left-0" : "right-0"
              )}
              data-testid="copilot-dock-resize"
            />
          )}

          {/* Polite announcements for finished answers and approval requests. */}
          <CopilotLiveRegion turns={turns} />
        </aside>
      )}
    </>
  );
});
