/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { observer } from "mobx-react";
// plane imports
import { LIVE_BASE_PATH, LIVE_BASE_URL } from "@plane/constants";
import { CollaborativeDocumentEditorWithRef } from "@plane/editor";
import type {
  CollaborationState,
  EditorRefApi,
  EditorTitleRefApi,
  TDisplayConfig,
  TFileHandler,
  TRealtimeConfig,
  TServerHandler,
} from "@plane/editor";
import { useTranslation } from "@plane/i18n";
import { Button } from "@makeplane/propel/components/button";
import type { TSearchEntityRequestPayload, TSearchResponse, TWebhookConnectionQueryParams } from "@plane/types";
import { ERowVariant, Row } from "@plane/blocks/layout";
import { cn, generateRandomColor, hslToHex } from "@plane/utils";
// components
import { EditorMentionsRoot } from "@/components/editor/embeds/mentions";
// hooks
import { useEditorMention } from "@/hooks/editor";
import { useMember } from "@/hooks/store/use-member";
import { useUser } from "@/hooks/store/user";
import { usePageFilters } from "@/hooks/use-page-filters";
import { useParseEditorContent } from "@/hooks/use-parse-editor-content";
// plane web imports
import type { TCustomEventHandlers } from "@/hooks/use-realtime-page-events";
import { useRealtimePageEvents } from "@/hooks/use-realtime-page-events";
import type { TExtendedEditorExtensionsConfig } from "@/hooks/pages";
import type { EPageStoreType } from "@/hooks/store";
import { useEditorFlagging } from "@/hooks/use-editor-flagging";
import { useWritingSelectionActions } from "@/components/copilot/writing-selection-actions";
// store
import type { TPageInstance } from "@/store/pages/base-page";
// local imports
import { PageContentLoader } from "../loaders/page-content-loader";
import { PageEditorHeaderRoot } from "./header";
import { PageContentBrowser } from "./summary";
import { ESectionLayout } from "@plane/editor";
import { useSectionGeneration } from "@/hooks/use-section-generation";
import { GenerateSectionsModal } from "@/components/copilot/generate-sections-modal";
import { InlineEditDialog } from "@/components/copilot/inline-edit-dialog";
import { useInlineEdit } from "@/hooks/use-inline-edit";
import { isRenderablePageHtml } from "@/hooks/use-page-fallback";
import { useSelectionAI, useSelectionAIMenuItem } from "@/hooks/use-selection-ai";
import { TemplatePickerDialog } from "@/components/copilot/template-picker-dialog";
import { GenerationRunBanner } from "@/components/copilot/generation-run-banner";
import { mergeGeneratedSections } from "@/components/copilot/template-section-html";
import { FillFromDocument } from "@/components/copilot/fill-from-document";
import { useTemplateSectionHandlers } from "@/hooks/use-template-section-handlers";
import { useOptionalPageCommentThreads } from "./comment-threads/provider";
import { PageEditorErrorBoundary } from "./page-editor-error-boundary";

export type TEditorBodyConfig = {
  fileHandler: TFileHandler;
};

export type TEditorBodyHandlers = {
  fetchEntity: (payload: TSearchEntityRequestPayload) => Promise<TSearchResponse>;
  getRedirectionLink: (pageId?: string) => string;
};

type Props = {
  /** Hand the page body editor to whoever must place comment marks in it. */
  setPageEditorRef?: (ref: React.RefObject<EditorRefApi | null>) => void;
  config: TEditorBodyConfig;
  editorReady: boolean;
  editorForwardRef: React.RefObject<EditorRefApi | null>;
  handleEditorReady: (status: boolean) => void;
  handleOpenNavigationPane: () => void;
  handlers: TEditorBodyHandlers;
  isNavigationPaneOpen: boolean;
  page: TPageInstance;
  webhookConnectionParams: TWebhookConnectionQueryParams;
  projectId?: string;
  workspaceSlug: string;
  storeType: EPageStoreType;
  customRealtimeEventHandlers?: TCustomEventHandlers;
  extendedEditorProps: TExtendedEditorExtensionsConfig;
  isFetchingFallbackBinary?: boolean;
  onCollaborationStateChange?: (state: CollaborationState) => void;
};

/**
 * Builds the collaboration WebSocket config from `window.location`. Web is a client-only app
 * (`ssr: false` in react-router.config.ts), so this never runs without a window, and the first
 * render already gets the config instead of switching to it after mount.
 */
function buildRealtimeConfig(webhookConnectionParams: TWebhookConnectionQueryParams): TRealtimeConfig | undefined {
  // Construct the WebSocket Collaboration URL
  try {
    const LIVE_SERVER_BASE_URL = LIVE_BASE_URL?.trim() || window.location.origin;
    const WS_LIVE_URL = new URL(LIVE_SERVER_BASE_URL);
    const isSecureEnvironment = window.location.protocol === "https:";
    WS_LIVE_URL.protocol = isSecureEnvironment ? "wss" : "ws";
    WS_LIVE_URL.pathname = `${LIVE_BASE_PATH}/collaboration`;

    // Append query parameters to the URL
    Object.entries(webhookConnectionParams)
      .filter(([_, value]) => value !== undefined && value !== null)
      .forEach(([key, value]) => {
        WS_LIVE_URL.searchParams.set(key, String(value));
      });

    // Construct realtime config
    return {
      url: WS_LIVE_URL.toString(),
    };
  } catch (error) {
    console.error("Error creating realtime config", error);
    return undefined;
  }
}

export const PageEditorBody = observer(function PageEditorBody(props: Props) {
  const {
    setPageEditorRef,
    config,
    editorForwardRef,
    handleEditorReady,
    handleOpenNavigationPane,
    handlers,
    isNavigationPaneOpen,
    page,
    storeType,
    webhookConnectionParams,
    projectId,
    workspaceSlug,
    extendedEditorProps,
    isFetchingFallbackBinary,
    onCollaborationStateChange,
  } = props;
  // refs
  const titleEditorRef = useRef<EditorTitleRefApi>(null);
  // states — sections dialog
  const [isSectionModalOpen, setIsSectionModalOpen] = useState(false);
  const [templatePickerOpen, setTemplatePickerOpen] = useState(false);
  const [fillFromDocumentOpen, setFillFromDocumentOpen] = useState(false);
  const templatePickerResolver = useRef<((html: string | null) => void) | null>(null);
  // store hooks
  const { data: currentUser } = useUser();
  const { getUserDetails } = useMember();
  // derived values
  const {
    id: pageId,
    isContentEditable,
    editor: { editorRef, updateAssetsList },
    setSyncingStatus,
  } = page;
  // The in-document "Regenerate" on a template section reopens the stored run
  // focused on that section; Accept writes only that section back.
  const { handlers: templateSectionHandlers, panel: sectionRegeneratePanel } = useTemplateSectionHandlers({
    workspaceSlug,
    projectId: projectId ?? "",
    targetKind: "page",
    targetId: pageId ?? "",
    getCurrentHtml: () => editorRef?.getDocument().html ?? "",
    onApply: (html) => editorRef?.setEditorValue(html),
  });
  // use editor mention
  const { fetchMentions } = useEditorMention({
    enableAdvancedMentions: true,
    searchEntity: handlers.fetchEntity,
  });
  // editor flaggings
  const { document: documentEditorExtensions } = useEditorFlagging({
    workspaceSlug,
    projectId,
    storeType,
  });
  // parse content
  const { getEditorMetaData } = useParseEditorContent({
    projectId,
    workspaceSlug,
  });
  // page filters
  const { fontSize, fontStyle, isFullWidth } = usePageFilters();
  // translation
  const { t } = useTranslation();
  // derived values
  const displayConfig: TDisplayConfig = useMemo(
    () => ({
      fontSize,
      fontStyle,
      wideLayout: isFullWidth,
    }),
    [fontSize, fontStyle, isFullWidth]
  );

  // Use the new hook to handle page events
  const { updatePageProperties } = useRealtimePageEvents({
    storeType,
    page,
    getUserDetails,
    handlers,
  });

  // Set syncing status when page changes and reset collaboration state
  useEffect(() => {
    setSyncingStatus("syncing");
    onCollaborationStateChange?.({
      stage: { kind: "connecting" },
      isServerSynced: false,
      isServerDisconnected: false,
    });
  }, [pageId, setSyncingStatus, onCollaborationStateChange]);

  // Section handlers are read by the ai-section node view: it needs to know
  // whether a block's prompt is outdated and how to regenerate that block.
  const { currentSectionVersion } = useSectionGeneration({
    workspaceSlug,
    projectId: projectId ?? null,
    layout: ESectionLayout.PAGE,
  });

  const handleRefreshSection = useCallback(() => {
    // The source document is not stored on a block, so regeneration asks for
    // it again rather than guessing what produced the section.
    setIsSectionModalOpen(true);
  }, []);

  // ``/template`` in pages offers the project's page templates.
  const handlePickTemplate = useCallback(
    () =>
      new Promise<string | null>((resolve) => {
        templatePickerResolver.current = resolve;
        setTemplatePickerOpen(true);
      }),
    []
  );

  const handleTemplatePicked = (html: string) => templatePickerResolver.current?.(html);

  const handleTemplateClose = () => {
    templatePickerResolver.current?.(null);
    templatePickerResolver.current = null;
    setTemplatePickerOpen(false);
  };

  // Inline AI edits: the ``/ai`` slash command and the selection bubble menu both
  // stream through this handler, which shows the Accept/Discard/Try-again dialog.
  const { onInlineEdit, dialogProps } = useInlineEdit(workspaceSlug);
  // What to do with a selected passage, inferred from the page it sits on and its title.
  const inlineEditForPage = useCallback(
    (params: Parameters<typeof onInlineEdit>[0]) =>
      onInlineEdit({ ...params, allowBackground: true, targetLabel: "the page body" }),
    [onInlineEdit]
  );
  const pageSelectionAI = useSelectionAI({
    workspaceSlug,
    document: { type: "page", title: page.name ?? "Untitled page", surface: "the page body" },
    onInlineEdit: inlineEditForPage,
    // A "Do" suggestion becomes a comment quoted on the selected passage.
    writeCommentPrompt: (instruction) =>
      `${instruction} Write only the comment text. I will add it as a comment on this page, quoted on the selected text.`,
  });
  const { selectionActions: pageAiMenuActions } = useSelectionAIMenuItem(pageSelectionAI);
  // "Ask copilot" on the page body: the selection bar's button and the right-click menu's row, both
  // capturing the selection as copilot context before the panel opens.
  const writingSelectionActions = useWritingSelectionActions();

  const serverHandler: TServerHandler = useMemo(
    () => ({
      onStateChange: (state) => {
        // Pass full state to parent
        onCollaborationStateChange?.(state);

        // Map collaboration stage to UI syncing status
        // Stage → UI mapping: disconnected → error | synced → synced | all others → syncing
        if (state.stage.kind === "disconnected") {
          setSyncingStatus("error");
        } else if (state.stage.kind === "synced") {
          setSyncingStatus("synced");
        } else {
          // initial, connecting, awaiting-sync, reconnecting → show as syncing
          setSyncingStatus("syncing");
        }
      },
    }),
    [setSyncingStatus, onCollaborationStateChange]
  );

  const realtimeConfig = useMemo(() => buildRealtimeConfig(webhookConnectionParams), [webhookConnectionParams]);

  const userConfig = useMemo(
    () => ({
      id: currentUser?.id ?? "",
      name: currentUser?.display_name ?? "",
      color: hslToHex(generateRandomColor(currentUser?.id ?? "")),
    }),
    [currentUser?.display_name, currentUser?.id]
  );

  const blockWidthClassName = cn(
    "mx-auto block w-full max-w-[720px] bg-transparent transition-all duration-200 ease-in-out",
    {
      "max-w-[1152px]": isFullWidth,
    }
  );

  // Comments on the page are mounted by the page root; the editor reads the
  // selection actions they expose and hands back its ref so a posted comment can
  // ask the live server to place the highlight in this very document.
  const pageCommentThreads = useOptionalPageCommentThreads();
  useEffect(() => {
    setPageEditorRef?.(editorForwardRef);
  }, [setPageEditorRef, editorForwardRef]);

  // Comment keyboard shortcuts: comment on the selection or caret, move to the
  // next/previous thread, and collapse an expanded margin card with Escape.
  useEffect(() => {
    if (!pageCommentThreads) return;
    const onKeyDown = (event: KeyboardEvent) => {
      const mod = event.metaKey || event.ctrlKey;
      if (mod && event.altKey && (event.key === "m" || event.key === "M")) {
        event.preventDefault();
        const text = editorRef?.getSelectedPlainText?.().trim() ?? "";
        if (text) {
          const { prefix, suffix } = editorRef?.getSelectionContext?.() ?? { prefix: "", suffix: "" };
          pageCommentThreads.selectionActions.onCommentSelection?.({ text, prefix, suffix });
        } else {
          pageCommentThreads.startCommentAtCaret();
        }
        return;
      }
      if (event.altKey && !mod && event.key === "ArrowDown") {
        event.preventDefault();
        pageCommentThreads.focusAdjacentThread(1);
        return;
      }
      if (event.altKey && !mod && event.key === "ArrowUp") {
        event.preventDefault();
        pageCommentThreads.focusAdjacentThread(-1);
        return;
      }
      if (event.key === "Escape" && !pageCommentThreads.isPanelOpen && pageCommentThreads.expandedThreadId) {
        pageCommentThreads.collapseThreadCard();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [pageCommentThreads, editorRef]);

  const isPageLoading = pageId === undefined || !realtimeConfig;

  if (isPageLoading) return <PageContentLoader className={blockWidthClassName} />;

  return (
    <Row
      className={cn(
        "vertical-scrollbar relative scrollbar-md flex size-full flex-col overflow-x-hidden overflow-y-auto duration-200"
      )}
      variant={ERowVariant.HUGGING}
    >
      <div id="page-content-container" className="relative w-full flex-shrink-0">
        {/* table of content */}
        {!isNavigationPaneOpen && (
          <div className="page-summary-container pointer-events-none absolute top-[64px] right-0 z-[5] h-full">
            <div className="pointer-events-auto sticky top-[72px]">
              <div className="group/page-toc relative px-page-x">
                {/* oxlint-disable-next-line jsx_a11y/click-events-have-key-events */}
                <div
                  className="max-h-[50vh] !cursor-pointer overflow-hidden"
                  // oxlint-disable-next-line jsx_a11y/prefer-tag-over-role
                  role="button"
                  aria-label={t("page_navigation_pane.outline_floating_button")}
                  onClick={handleOpenNavigationPane}
                >
                  <PageContentBrowser className="overflow-y-auto" editorRef={editorRef} showOutline />
                </div>
                <div className="vertical-scrollbar pointer-events-none absolute top-0 right-0 scrollbar-sm max-h-[70vh] w-52 translate-x-1/2 overflow-y-scroll rounded-sm bg-surface-2 p-4 whitespace-nowrap opacity-0 transition-all duration-300 group-hover/page-toc:pointer-events-auto group-hover/page-toc:-translate-x-1/4 group-hover/page-toc:opacity-100">
                  <PageContentBrowser className="overflow-y-auto" editorRef={editorRef} />
                </div>
              </div>
            </div>
          </div>
        )}
        <div>
          <div className="page-header-container group/page-header">
            <div className={blockWidthClassName}>
              <PageEditorHeaderRoot page={page} projectId={projectId} />
            </div>
          </div>
          {/* A finished, unaccepted generation run waits here: Review opens the
              window, Dismiss resolves it. */}
          {projectId && (
            <div className={blockWidthClassName}>
              <GenerationRunBanner
                workspaceSlug={workspaceSlug}
                projectId={projectId}
                targetKind="page"
                targetId={pageId}
                onAccept={({ run, useGenerated, discarded }) => {
                  const current = editorRef?.getDocument().html ?? "";
                  const html = mergeGeneratedSections(current, run, run.template_id, useGenerated, discarded);
                  if (html) editorRef?.setEditorValue(html);
                }}
              />
            </div>
          )}

          {/* The page's "Fill from document" entry: a template picker plus the
              generation window, merged into the page on Accept. */}
          {projectId && isContentEditable && (
            <div className={cn(blockWidthClassName, "flex items-center gap-2")}>
              <Button
                variant="secondary"
                size="sm"
                stretch="auto"
                label="Fill from document"
                onClick={() => setFillFromDocumentOpen(true)}
              />
              <FillFromDocument
                workspaceSlug={workspaceSlug}
                projectId={projectId}
                kind="page"
                targetKind="page"
                targetId={pageId}
                getCurrentHtml={() => editorRef?.getDocument().html ?? ""}
                onApply={(html) => editorRef?.setEditorValue(html)}
                open={fillFromDocumentOpen}
                onOpenChange={setFillFromDocumentOpen}
              />
            </div>
          )}
          {/* A stored body that is not a document at all is reported in place of the editor:
              drawing its source text as a document would save it back over the page. */}
          {!isRenderablePageHtml(page.description_html) ? (
            <div className="flex items-start gap-2 py-6 text-body-sm-regular text-tertiary" role="alert">
              The document body could not be read. It has been left untouched; ask an administrator to check it.
            </div>
          ) : (
            <PageEditorErrorBoundary page={page} projectId={projectId} workspaceSlug={workspaceSlug}>
              <CollaborativeDocumentEditorWithRef
                editable={isContentEditable}
                id={pageId}
                fileHandler={config.fileHandler}
                handleEditorReady={handleEditorReady}
                ref={editorForwardRef}
                titleRef={titleEditorRef}
                containerClassName="h-full p-0 pb-64"
                displayConfig={displayConfig}
                getEditorMetaData={getEditorMetaData}
                mentionHandler={{
                  searchCallback: async (query) => {
                    const res = await fetchMentions(query);
                    if (!res) throw new Error("Failed in fetching mentions");
                    return res;
                  },
                  // oxlint-disable-next-line no-shadow
                  renderComponent: (props) => <EditorMentionsRoot {...props} />,
                  getMentionedEntityDetails: (id: string) => ({ display_name: getUserDetails(id)?.display_name ?? "" }),
                }}
                updatePageProperties={updatePageProperties}
                realtimeConfig={realtimeConfig}
                serverHandler={serverHandler}
                user={userConfig}
                disabledExtensions={documentEditorExtensions.disabled}
                flaggedExtensions={documentEditorExtensions.flagged}
                aiHandler={{
                  currentSectionVersion,
                  onRefreshSection: handleRefreshSection,
                  onPickTemplate: handlePickTemplate,
                  onFillFromDocument: () => setFillFromDocumentOpen(true),
                  templateSectionHandlers,
                  // The page body names itself, so the review dialog says where an
                  // accepted draft lands and can hand a long ask to the Copilot.
                  onInlineEdit: (params) =>
                    onInlineEdit({ ...params, allowBackground: true, targetLabel: "the page body" }),
                  // What to do with a selected passage, inferred from the page it is on.
                  selectionAI: pageSelectionAI,
                }}
                onAssetChange={updateAssetsList}
                extendedEditorProps={extendedEditorProps}
                isFetchingFallbackBinary={isFetchingFallbackBinary}
                // A body that could not be loaded is reported, not drawn as source text: an
                // edit to that text would save it back over the page. An empty page (or one
                // still arriving) is a normal, empty body.
                selectionActions={{
                  ...pageCommentThreads?.selectionActions,
                  ...(pageCommentThreads ? { renderCommentCard: pageCommentThreads.renderCommentCard } : {}),
                  ...pageAiMenuActions,
                  // The selection bar's "Ask copilot" button and the right-click menu's row are the one
                  // hook, so the body carries neither without the other.
                  ...writingSelectionActions,
                }}
              />
            </PageEditorErrorBoundary>
          )}
          <GenerateSectionsModal
            isOpen={isSectionModalOpen}
            onClose={() => setIsSectionModalOpen(false)}
            workspaceSlug={workspaceSlug}
            projectId={projectId ?? null}
            layout={ESectionLayout.PAGE}
            getEditorRef={() => editorRef}
          />
          <InlineEditDialog {...dialogProps} />
          {sectionRegeneratePanel}
          {projectId && (
            <TemplatePickerDialog
              isOpen={templatePickerOpen}
              workspaceSlug={workspaceSlug}
              projectId={projectId}
              kind="page"
              onClose={handleTemplateClose}
              onPick={handleTemplatePicked}
            />
          )}
        </div>
      </div>
    </Row>
  );
});
