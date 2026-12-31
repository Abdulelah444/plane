/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * An un-posted draft anchor that never touches the collaborative document.
 *
 * A real comment thread is a ProseMirror `comment` mark (or a `comment-spot`
 * node) inside the Yjs document, so it syncs to every editor and persists. An
 * un-posted draft must NOT: it is one person's private working state and would
 * otherwise become a shared edit the next visitor has to notice and remove.
 *
 * This plugin keeps drafts as in-memory decorations keyed by a fresh thread id:
 * a quoted range is an inline decoration, a caret spot a widget decoration.
 * Positions are mapped through every transaction so both follow edits, and they
 * vanish with reload, crash or leaving the page, because nothing is written to
 * the document. The real mark/node is written only when the comment is posted.
 */

import type { Editor } from "@tiptap/core";
import { Plugin, PluginKey } from "@tiptap/pm/state";
import type { Mapping } from "@tiptap/pm/transform";
import { Decoration, DecorationSet } from "@tiptap/pm/view";
// local imports
import { COMMENT_MARK_ATTRIBUTE } from "@/extensions/comment";

/** Class on a draft's rendered span/glyph; the styles mirror the real anchor. */
export const DRAFT_COMMENT_CLASS = "comment-thread-draft";
/** Attribute on a draft spot's widget element (never the real `data-comment-thread-id`). */
export const DRAFT_SPOT_ATTRIBUTE = "data-draft-spot-id";

/** One draft's anchor: a quoted range, or a caret spot (`from === to`). */
export type DraftComment = {
  threadId: string;
  kind: "range" | "spot";
  from: number;
  to: number;
};

type DraftCommentMeta = { add: DraftComment } | { remove: string };

export const draftCommentPluginKey = new PluginKey<DraftCommentState>("draftComment");

type DraftCommentState = {
  drafts: DraftComment[];
  decorations: DecorationSet;
};

const spotWidget = (threadId: string) => {
  const element = document.createElement("comment-spot");
  element.setAttribute(DRAFT_SPOT_ATTRIBUTE, threadId);
  element.setAttribute(COMMENT_MARK_ATTRIBUTE, threadId);
  element.classList.add(DRAFT_COMMENT_CLASS);
  return element;
};

const buildDecorations = (doc: Editor["state"]["doc"], drafts: DraftComment[]) =>
  DecorationSet.create(
    doc,
    drafts.map((draft) =>
      draft.kind === "spot"
        ? Decoration.widget(draft.from, () => spotWidget(draft.threadId), { side: -1, key: draft.threadId })
        : Decoration.inline(
            draft.from,
            draft.to,
            { class: DRAFT_COMMENT_CLASS },
            { inclusiveStart: false, inclusiveEnd: false }
          )
    )
  );

const mapDraft = (draft: DraftComment, mapping: Mapping): DraftComment => ({
  ...draft,
  from: mapping.map(draft.from),
  to: mapping.map(draft.to),
});

export const DraftCommentPlugin = () =>
  new Plugin<DraftCommentState>({
    key: draftCommentPluginKey,
    state: {
      init: () => ({ drafts: [], decorations: DecorationSet.empty }),
      apply: (tr, value, _oldState, newState) => {
        let drafts = value.drafts;
        const meta = tr.getMeta(draftCommentPluginKey) as DraftCommentMeta | undefined;

        if (meta) {
          drafts =
            "remove" in meta
              ? drafts.filter((draft) => draft.threadId !== meta.remove)
              : [...drafts.filter((draft) => draft.threadId !== meta.add.threadId), meta.add];
        } else if (tr.docChanged) {
          // An edit: move each draft with the edit so the highlight/glyph stays on
          // the text it was anchored to, and drop a range whose text was deleted.
          drafts = drafts
            .map((draft) => mapDraft(draft, tr.mapping))
            .filter((draft) => draft.kind === "spot" || draft.from < draft.to);
        }

        const decorations = meta || tr.docChanged ? buildDecorations(newState.doc, drafts) : value.decorations;
        return { drafts, decorations };
      },
    },
    props: {
      decorations(state) {
        return draftCommentPluginKey.getState(state)?.decorations ?? DecorationSet.empty;
      },
    },
  });

/** Every draft currently anchored, in the order they were started. */
export function getDraftCommentThreads(editor: Editor): DraftComment[] {
  return draftCommentPluginKey.getState(editor.state)?.drafts ?? [];
}

/** Anchor a local quoted-range draft on the current selection. */
export function setDraftCommentOnSelection(editor: Editor, threadId: string): boolean {
  if (!threadId) return false;
  const { from, to, empty } = editor.state.selection;
  if (empty || from === to) return false;
  editor.view.dispatch(editor.state.tr.setMeta(draftCommentPluginKey, { add: { threadId, kind: "range", from, to } }));
  return true;
}

/** Anchor a local caret-spot draft at the caret (from === to); null off a caret. */
export function setDraftSpotAtCaret(editor: Editor, threadId: string): boolean {
  if (!threadId) return false;
  const { from, to, empty } = editor.state.selection;
  if (!empty) return false;
  editor.view.dispatch(editor.state.tr.setMeta(draftCommentPluginKey, { add: { threadId, kind: "spot", from, to } }));
  return true;
}

/** Drop one local draft (a range highlight or a spot glyph; no document change). */
export function removeDraftComment(editor: Editor, threadId: string): boolean {
  if (!threadId) return false;
  editor.view.dispatch(editor.state.tr.setMeta(draftCommentPluginKey, { remove: threadId }));
  return true;
}
