/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { JSONContent } from "../../editor";
import type { EIssueCommentAccessSpecifier } from "../../enums";
import type { TFileSignedURLResponse } from "../../file";
import type { IUserLite } from "../../users";
import type { IWorkspaceLite } from "../../workspace";
import type {
  TIssueActivityWorkspaceDetail,
  TIssueActivityProjectDetail,
  TIssueActivityIssueDetail,
  TIssueActivityUserDetail,
} from "./base";

export type TCommentReaction = {
  id: string;
  reaction: string;
  actor: string;
  actor_detail: IUserLite;
};

/**
 * Anchor metadata for a comment attached to a quoted range of the work item
 * description. The highlighted range in the description HTML is the
 * `<mark data-comment-thread-id="...">` wrapper whose id matches `thread_id`.
 */
/**
 * A structural anchor target: a comment pinned to a templated data block by a
 * stable id instead of a text substring. `id` is the code-assigned card/row id
 * (R3, T2); `fieldKey` names the field for a `field` target. Survives
 * regeneration when the id does, and orphans when it disappears.
 */
export type TCommentAnchorTarget =
  | { kind: "card"; id: string }
  | { kind: "row"; id: string }
  | { kind: "field"; id: string; fieldKey: string };

export type TIssueCommentAnchor = {
  id: string;
  thread_id: string;
  quoted_text: string;
  prefix: string;
  suffix: string;
  /** Present when the comment is anchored to a card/row/field id. */
  target?: TCommentAnchorTarget | null;
  /** Set on every anchor of a thread once it is resolved; null when open. */
  resolved_at?: string | null;
  resolved_by?: string | null;
  created_at: string;
  updated_at: string;
};

/**
 * The payload sent when creating an anchored comment. `thread_id` is generated
 * on the client so the same id can be written into the description mark and the
 * comment anchor in one step.
 */
export type TCreateCommentAnchor = {
  thread_id: string;
  quoted_text: string;
  prefix?: string;
  suffix?: string;
  target?: TCommentAnchorTarget;
};

export type TIssueComment = {
  id: string;
  workspace: string;
  workspace_detail: TIssueActivityWorkspaceDetail;
  project: string;
  project_detail: TIssueActivityProjectDetail;
  issue: string;
  issue_detail: TIssueActivityIssueDetail;
  actor: string;
  actor_detail: TIssueActivityUserDetail;
  created_at: string;
  edited_at?: string | undefined;
  updated_at: string;
  created_by: string | undefined;
  updated_by: string | undefined;
  attachments: any[];
  comment_reactions: any[];
  comment_stripped: string;
  comment_html: string;
  comment_json: JSONContent;
  external_id: string | undefined;
  external_source: string | undefined;
  access: EIssueCommentAccessSpecifier;
  /**
   * The quoted ranges this comment is anchored to in the description. A comment
   * can carry several anchors (several highlights picked into one comment).
   */
  anchors: TIssueCommentAnchor[];
};

/**
 * A description that is about to be saved with one or more comment threads
 * applied to quoted ranges. Sent alongside the anchored comment so the
 * highlights and their thread ids are committed together.
 */
export type TAnchoredCommentDraft = {
  anchors: TCreateCommentAnchor[];
  description_html: string;
};

export type TCommentsOperations = {
  copyCommentLink: (commentId: string) => void;
  createComment: (data: TCreateCommentData) => Promise<Partial<TIssueComment> | undefined>;
  updateComment: (commentId: string, data: Partial<TIssueComment>) => Promise<void>;
  removeComment: (commentId: string) => Promise<void>;
  uploadCommentAsset: (blockId: string, file: File, commentId?: string) => Promise<TFileSignedURLResponse>;
  duplicateCommentAsset: (assetId: string, commentId?: string) => Promise<{ asset_id: string }>;
  addCommentReaction: (commentId: string, reactionEmoji: string) => Promise<void>;
  deleteCommentReaction: (commentId: string, reactionEmoji: string) => Promise<void>;
  react: (commentId: string, reactionEmoji: string, userReactions: string[]) => Promise<void>;
  reactionIds: (commentId: string) =>
    | {
        [reaction: string]: string[];
      }
    | undefined;
  userReactions: (commentId: string) => string[] | undefined;
  getReactionUsers: (reaction: string, reactionIds: Record<string, string[]>) => string;
  /** Resolve (or reopen) an anchored comment thread by its `thread_id`. */
  setThreadResolved: (threadId: string, resolved: boolean) => Promise<void>;
};

export type TIssueCommentMap = {
  [issue_id: string]: TIssueComment;
};

export type TIssueCommentIdMap = {
  [issue_id: string]: string[];
};

/**
 * The payload accepted by the comment-create path: comment fields plus an
 * optional list of create-shape anchors (no server-assigned id/timestamps yet).
 */
export type TCreateCommentData = Partial<Omit<TIssueComment, "anchors">> & {
  anchors?: TCreateCommentAnchor[];
};

export interface ActorDetail {
  avatar_url?: string;
  display_name?: string;
  first_name?: string;
  is_bot?: boolean;
  id?: string;
  last_name?: string;
}

export interface IssueDetail {
  id: string;
  name: string;
  description: Description;
  description_html: string;
  priority: string;
  start_date: null;
  target_date: null;
  sequence_id: number;
  sort_order: number;
}

export interface Description {
  type: string;
  content: DescriptionContent[];
}

export interface DescriptionContent {
  type: string;
  attrs?: Attrs;
  content: ContentContent[];
}

export interface Attrs {
  level: number;
}

export interface ContentContent {
  text: string;
  type: string;
}

export interface ProjectDetail {
  id: string;
  identifier: string;
  name: string;
  cover_image: string;
  icon_prop: null;
  emoji: string;
  description: string;
}

export type TIssuePublicComment = {
  actor_detail: ActorDetail;
  access: string;
  actor: string;
  attachments: any[];
  comment_html: string;
  comment_reactions: {
    actor_detail: ActorDetail;
    comment: string;
    id: string;
    reaction: string;
  }[];
  comment_stripped: string;
  created_at: Date;
  created_by: string;
  id: string;
  is_member: boolean;
  issue: string;
  issue_detail: IssueDetail;
  project: string;
  project_detail: ProjectDetail;
  updated_at: Date;
  updated_by: string;
  workspace: string;
  workspace_detail: IWorkspaceLite;
};
