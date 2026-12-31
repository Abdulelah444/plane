/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// editors
export {
  CollaborativeDocumentEditorWithRef,
  DocumentEditorWithRef,
  LiteTextEditorWithRef,
  RichTextEditorWithRef,
} from "@/components/editors";

// constants
export * from "@/constants/common";

// helpers
export * from "@/helpers/common";
export * from "@/helpers/yjs-utils";
export {
  COMMENT_THREAD_ANY_SELECTOR,
  COMMENT_THREAD_FLASH_CLASS,
  COMMENT_THREAD_RESOLVED_CLASS,
  commentSpotSelector,
  commentThreadSelector,
  flashCommentThread,
  getCommentThreadAtSelection,
  getCommentThreadLocations,
  getCommentThreadPositions,
  getDraftCommentAnchor,
  getSelectedPlainText,
  getSelectionContext,
  getCommentTargetAtSelection,
  insertCommentSpotAtPosition,
  removeCommentThread,
  revealCommentThread,
  scrollToCommentThread,
  setCommentMarkOnRange,
  setResolvedCommentThreads,
  setCommentThreadOnSelection,
} from "@/helpers/comment-thread";
export type { TCommentDraftAnchor, TCommentThreadLocation } from "@/helpers/comment-thread";
export {
  DRAFT_COMMENT_CLASS,
  getDraftCommentThreads,
  removeDraftComment,
  setDraftCommentOnSelection,
  setDraftSpotAtCaret,
} from "@/plugins/draft-comment";
export type { DraftComment } from "@/plugins/draft-comment";
export {
  collectCommentGutterItems,
  sortGutterBubbles,
  placeGutterCards,
  GUTTER_CARD_GAP,
} from "@/helpers/comment-gutter";
export type { TCommentGutterBubble, TCommentGutterItem } from "@/helpers/comment-gutter";

export { CORE_EXTENSIONS } from "@/constants/extension";
export { ADDITIONAL_EXTENSIONS } from "@/constants/extensions";

// types
export * from "@/types";

// additional exports
export { TrailingNode } from "@/extensions/trailing-node";
export { CommentMark, CommentMarkExtension, CommentSpot, COMMENT_MARK_ATTRIBUTE } from "@/extensions/comment";
export {
  PAGE_COMMENT_MARK_EVENT,
  PAGE_COMMENT_MARK_RESULT_EVENT,
  pageCommentMarkPayload,
  parsePageCommentMarkRequest,
  requestPageCommentMark,
  waitForPageCommentMark,
} from "@/helpers/comment-mark-events";
export type { TPageCommentMarkRequest, TPageCommentMarkResult } from "@/helpers/comment-mark-events";
export {
  applyCommentMarkTargets,
  applyCommentSpotTargets,
  commentMarkRuns,
  documentHasSpot,
  documentHasThread,
  findSpotGap,
} from "@/helpers/comment-mark-doc";
export type { TApplyCommentMarksResult } from "@/helpers/comment-mark-doc";
export type { CommentMarkOptions, CommentSpotOptions } from "@/extensions/comment";
export { CommentGutter } from "@/components/editors/comment-gutter";
export { collectDocumentNames, unknownSchemaExtensions, unknownSchemaNames } from "@/helpers/unknown-schema";
export type { TUnknownSchemaNames } from "@/helpers/unknown-schema";
export { DOCUMENT_SCHEMA_VERSION, documentSchemaFingerprint } from "@/helpers/schema-version";
export type { TDocumentSchemaVersion } from "@/helpers/schema-version";
export { getCommentSpotFromSelection, insertCommentSpotAtSelection, removeCommentSpot } from "@/helpers/comment-spot";
export type { TCommentSpotInsertResult } from "@/helpers/comment-spot";
export { AISectionExtension, ESectionAttributeNames, ESectionLayout, ESectionStatus } from "@/extensions/ai-section";
export { DataBlockExtension } from "@/extensions/data-block/extension";
export type { TDataBlockCommentHandlers } from "@/extensions/data-block/extension";
export {
  HTML_BLOCK_SANDBOX,
  HTML_BLOCK_MESSAGE_KEY,
  HTML_BLOCK_SHELL_SCRIPT,
  HTML_BLOCK_STORAGE_SHIM,
  HTML_BLOCK_THEME_COLORS,
  buildSrcDoc,
  withInitialTheme,
  withShellMeta,
  readAppTheme,
} from "@/extensions/data-block/sandbox";
export type { THtmlBlockFrameMessage, THtmlBlockHostMessage, THtmlBlockTheme } from "@/extensions/data-block/sandbox";
export { setChartRenderer, getChartRenderer } from "@/extensions/data-block/chart";
export type { TChartRenderer } from "@/extensions/data-block/chart";
// The one Mermaid renderer: the editor's block and every preview share it.
export { MermaidDiagramView, renderMermaidDiagram } from "@/extensions/data-block/mermaid-view";
export type { TMermaidRenderState } from "@/extensions/data-block/mermaid-view";
export { parseMermaid, hasDiagramSource, mermaidErrorMessage } from "@/extensions/data-block/mermaid-diagram";
// Where a Vault reference becomes the document's served URL (fragment navigation
// works there, which is what the Vault preview and the editor block both use).
export { vaultDocumentUrl } from "@/extensions/data-block/document-url";
export type { TDocumentSource } from "@/extensions/data-block/document-url";
// How a preview hands "place this in a work item" back to the host app.
export { HtmlBlockPlace } from "@/extensions/data-block/html-block-place";
export type {
  IPlaceIssueStore,
  IVisualPlacePort,
  TPlaceSourceResult,
  TPlaceSourceTarget,
} from "@/extensions/data-block/place-port";
export {
  DATA_BLOCK_TYPES,
  visualKindOf,
  emptyBlockData,
  dataBlockToHtml,
  dataBlockTitle,
} from "@/extensions/data-block/types";
export type {
  TDataBlockData,
  TDataBlockType,
  THtmlBlockData,
  TMermaidBlockData,
  TChartBlockData,
  TVisualKind,
} from "@/extensions/data-block/types";
export type { AISectionExtensionStorage, TSectionBlockAttributes } from "@/extensions/ai-section";
