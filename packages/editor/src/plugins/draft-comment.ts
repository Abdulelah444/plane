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
 * They follow edits and vanish with reload, crash or leaving the page, because
 * nothing is written to the document. The real mark/node is written only when
 * the comment is posted.
 *
 * On a collaborative editor y-tiptap applies every remote change as one
 * whole-document `replace(0, size, …)`, so a plain ProseMirror mapping collapses:
 * a remote edit would lose or move every draft (and the caret). When the editor
 * is bound to a Yjs document, a draft's ends are therefore stored as Yjs
 * relative positions (the same mechanism y-tiptap uses for the user's cursor)
 * and resolved against the binding whenever they are read. Editors without Yjs
 * keep the plain ProseMirror mapping. `apply` reads the binding through the
 * view's previous state (`ySyncPluginKey` state is not recomputed inside our
 * `apply`, and the binding object is stable), which is why the plugin is built
 * with the editor instance.
 */

import type { Editor } from "@tiptap/core";
import type { EditorState } from "@tiptap/pm/state";
import { Plugin, PluginKey } from "@tiptap/pm/state";
import { Decoration, DecorationSet } from "@tiptap/pm/view";
import type { EditorView } from "@tiptap/pm/view";
import type * as Y from "yjs";
import {
  absolutePositionToRelativePosition,
  relativePositionToAbsolutePosition,
  ySyncPluginKey,
} from "@tiptap/y-tiptap";
import type { Node as PMNode } from "@tiptap/pm/model";
import type { AbstractType } from "yjs";
// local imports
import { DRAFT_COMMENT_CLASS, DRAFT_SPOT_ATTRIBUTE } from "./draft-comment-attributes";

export { DRAFT_COMMENT_CLASS, DRAFT_SPOT_ATTRIBUTE };

/** One draft's anchor: a quoted range, or a caret spot (`from === to`). */
export type DraftComment = {
  threadId: string;
  kind: "range" | "spot";
  from: number;
  to: number;
};

/** A draft as stored: ProseMirror positions, plus Yjs anchors on a collaborative editor. */
type DraftRecord = DraftComment & {
  /** Yjs anchor of `from` (assoc -1: text typed exactly there stays outside the draft). */
  startRel?: unknown;
  /** Yjs anchor of `to` (assoc -1: typing at the right edge of a range does not extend it). */
  endRel?: unknown;
};

type DraftCommentMeta = { add: DraftComment } | { remove: string };

export const draftCommentPluginKey = new PluginKey<DraftCommentState>("draftComment");

type DraftCommentState = {
  drafts: DraftRecord[];
  decorations: DecorationSet;
};

/** The binding fields of the `ySyncPluginKey` state we use. */
type YSyncBinding = {
  doc?: Y.Doc;
  type?: Y.XmlFragment;
  // y-tiptap's ProsemirrorMapping: a Y type → the ProseMirror node (or text run) it maps to.
  mapping?: Map<AbstractType<any>, PMNode | PMNode[]>;
};

/** The binding of the editor's Yjs document, or null when the editor has no Collaboration. */
const yBindingOf = (state: EditorState): YSyncBinding | null => {
  try {
    const sync = ySyncPluginKey.getState(state) as { binding?: YSyncBinding } | null | undefined;
    return sync?.binding ?? null;
  } catch {
    return null;
  }
};

const spotWidget = (threadId: string) => {
  const element = document.createElement("comment-spot");
  // A draft is not a real thread: only the draft attribute marks it. The real
  // `data-comment-thread-id` is what every thread walk reads as an anchor.
  element.setAttribute(DRAFT_SPOT_ATTRIBUTE, threadId);
  element.classList.add(DRAFT_COMMENT_CLASS);
  return element;
};

/** Resolve a Yjs anchor in the current state; null when its block is gone. */
const resolveInYjs = (state: EditorState, rel: unknown): number | null => {
  const binding = yBindingOf(state);
  if (!binding?.doc || !binding.type || !binding.mapping || rel == null) return null;
  try {
    const pos = relativePositionToAbsolutePosition(binding.doc, binding.type, rel, binding.mapping);
    return typeof pos === "number" ? pos : null;
  } catch {
    return null;
  }
};

/** A draft's positions in this state: the Yjs anchors when collaborative, else the mapped ones. */
function resolvedDraft(state: EditorState, draft: DraftRecord): DraftComment {
  if (draft.startRel == null) {
    return { threadId: draft.threadId, kind: draft.kind, from: draft.from, to: draft.to };
  }
  const from = resolveInYjs(state, draft.startRel);
  if (from == null) return { threadId: draft.threadId, kind: draft.kind, from: -1, to: -1 };
  if (draft.kind === "spot") return { threadId: draft.threadId, kind: "spot", from, to: from };
  return { threadId: draft.threadId, kind: "range", from, to: resolveInYjs(state, draft.endRel) ?? from };
}

/** Every record's resolved anchor at this state (drops nothing; callers decide). */
const resolveAll = (state: EditorState, drafts: DraftRecord[]): DraftComment[] =>
  drafts.map((draft) => resolvedDraft(state, draft));

/**
 * Resolve the drafts for the state being built by `apply`:
 * - a plain draft uses the mapped numbers in `newState`;
 * - a Yjs-anchored one resolves through the binding. When entering the state the
 *   binding is reachable from `newState`; while `apply` runs (y-tiptap's own
 *   `apply` has replaced the ySync state with a fresh object, without the
 *   binding) it is reachable from `oldState` — and its mapping was already
 *   refilled for the new document by y-tiptap before the dispatch.
 */
const resolveAllWith = (newState: EditorState, oldState: EditorState, drafts: DraftRecord[]): DraftComment[] =>
  drafts.map((draft) => {
    if (draft.startRel == null) {
      return { threadId: draft.threadId, kind: draft.kind, from: draft.from, to: draft.to };
    }
    const binding = yBindingOf(newState) ?? yBindingOf(oldState);
    if (!binding?.doc || !binding.type || !binding.mapping) {
      return resolvedDraft(newState, draft);
    }
    const from = relativePositionToAbsolutePosition(binding.doc, binding.type, draft.startRel, binding.mapping);
    if (from == null) return { threadId: draft.threadId, kind: draft.kind, from: -1, to: -1 };
    if (draft.kind === "spot") return { threadId: draft.threadId, kind: "spot", from, to: from };
    const to = relativePositionToAbsolutePosition(binding.doc, binding.type, draft.endRel, binding.mapping);
    return { threadId: draft.threadId, kind: "range", from, to: typeof to === "number" ? to : from };
  });

const buildDecorations = (state: EditorState, drafts: DraftComment[]): DecorationSet =>
  DecorationSet.create(
    state.doc,
    drafts.flatMap((draft) => {
      if (draft.kind === "spot") {
        if (draft.from < 0 || draft.from > state.doc.content.size) return [];
        return [Decoration.widget(draft.from, () => spotWidget(draft.threadId), { side: -1, key: draft.threadId })];
      }
      if (draft.from < 0 || draft.from >= draft.to) return [];
      return [
        Decoration.inline(
          draft.from,
          draft.to,
          { class: DRAFT_COMMENT_CLASS },
          { inclusiveStart: false, inclusiveEnd: false }
        ),
      ];
    })
  );

/**
 * The plugin bound to an editor: collaborative editors store each draft as Yjs
 * relative positions and re-resolve them on every document change (local or
 * the binding's whole-document replace); plain editors map them through the
 * transaction.
 */
export const DraftCommentPlugin = (editor?: Editor) =>
  new Plugin<DraftCommentState>({
    key: draftCommentPluginKey,
    state: {
      init: () => ({ drafts: [], decorations: DecorationSet.empty }),
      apply: (tr, value, _oldState, newState) => {
        let drafts = value.drafts;
        const meta = tr.getMeta(draftCommentPluginKey) as DraftCommentMeta | undefined;

        if (meta && "add" in meta) {
          const add: DraftRecord = { ...meta.add };
          // Capture the Yjs anchors from the state the draft was made in: its
          // ends are relative positions, not numbers that a later replace moves.
          // Read the binding from the OLD state: this state is the transaction that
          // ADDS the draft, and on a collaborative editor the binding's Yjs doc may
          // already hold a newer document (a remote change queued in the same tick)
          // than the ProseMirror doc here, so the new state (or the view, which may
          // not have installed it yet) would measure against the wrong doc — or the
          // Yjs type for `pos` would not exist and no anchor would be stored.
          const binding =
            yBindingOf(_oldState) ?? (editor ? yBindingOf(viewOfEditor(editor)?.state ?? _oldState) : null);
          if (binding?.doc && binding.type && binding.mapping) {
            try {
              add.startRel = absolutePositionToRelativePosition(meta.add.from, binding.type, binding.mapping);
              add.endRel =
                meta.add.kind === "spot"
                  ? undefined
                  : absolutePositionToRelativePosition(meta.add.to, binding.type, binding.mapping);
            } catch {
              add.startRel = undefined;
              add.endRel = undefined;
            }
          }
          drafts = [...drafts.filter((draft) => draft.threadId !== add.threadId), add];
        } else if (meta && "remove" in meta) {
          drafts = drafts.filter((draft) => draft.threadId !== meta.remove);
        } else if (tr.docChanged) {
          // Plain-editor mapping. On a collaborative editor the transaction is
          // the binding's whole-document replace and these numbers are unused
          // (`startRel` wins in resolvedDraft).
          drafts = drafts.map((draft) => {
            const from = tr.mapping.map(draft.from);
            const to = draft.kind === "spot" ? from : tr.mapping.map(draft.to);
            return { ...draft, from, to: draft.kind === "spot" ? from : to };
          });
        }

        // Resolve the drafts in the state being built. On a plain editor the
        // mapped numbers in `drafts` are right for `newState`. On a collaborative
        // editor the Yjs anchors resolve through the binding: its `mapping` is the
        // same object y-tiptap refills before dispatching a whole-document
        // replace, so the old state's binding already knows the new document's
        // node sizes (and only the old state carries it while `apply` runs).
        if (tr.docChanged) {
          // Drop a plain draft whose mapped range collapsed (its words were
          // deleted); a Yjs-anchored one stays listed (resolved to -1/-1) so the
          // composer can still say the words went away.
          drafts = drafts.filter((draft) => draft.startRel != null || draft.kind === "spot" || draft.from < draft.to);
        }
        const decorations =
          meta || tr.docChanged
            ? buildDecorations(newState, resolveAllWith(newState, _oldState, drafts))
            : value.decorations;
        return { drafts, decorations };
      },
    },
    props: {
      decorations(state) {
        return draftCommentPluginKey.getState(state)?.decorations ?? DecorationSet.empty;
      },
    },
  });

/** Every draft currently anchored; a draft whose words were deleted resolves to -1/-1. */
export function getDraftCommentThreads(editor: Editor): DraftComment[] {
  const pluginState = draftCommentPluginKey.getState(editor.state);
  if (!pluginState) return [];
  return resolveAll(editor.state, pluginState.drafts);
}

/** The mounted view of an editor, or null while it is being recreated (Lock/Unlock). */
function viewOfEditor(editor: Editor): EditorView | null {
  try {
    return editor.view?.dom ? editor.view : null;
  } catch {
    return null;
  }
}

/** Anchor a local quoted-range draft on the current selection. */
export function setDraftCommentOnSelection(editor: Editor, threadId: string): boolean {
  if (!threadId) return false;
  const { from, to, empty } = editor.state.selection;
  if (empty || from === to) return false;
  const view = viewOfEditor(editor);
  if (view)
    view.dispatch(editor.state.tr.setMeta(draftCommentPluginKey, { add: { threadId, kind: "range", from, to } }));
  return true;
}

/** Anchor a local caret-spot draft at the caret (from === to); null off a caret. */
export function setDraftSpotAtCaret(editor: Editor, threadId: string): boolean {
  if (!threadId) return false;
  const { from, to, empty } = editor.state.selection;
  if (!empty) return false;
  const view = viewOfEditor(editor);
  if (view)
    view.dispatch(editor.state.tr.setMeta(draftCommentPluginKey, { add: { threadId, kind: "spot", from, to } }));
  return true;
}

/** Drop one local draft (a range highlight or a spot glyph; no document change). */
export function removeDraftComment(editor: Editor, threadId: string): boolean {
  if (!threadId) return false;
  const view = viewOfEditor(editor);
  if (view) view.dispatch(editor.state.tr.setMeta(draftCommentPluginKey, { remove: threadId }));
  return true;
}
