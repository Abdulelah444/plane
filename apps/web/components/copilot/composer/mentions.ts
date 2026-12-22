/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TSearchResponse } from "@plane/types";

import type { TCopilotContextInput } from "@/store/copilot-context.store";

/**
 * Mention model for the Copilot composer.
 *
 * A mention is a lightweight, context-free pointer: what the user @-referenced
 * and just enough to (a) render a row in the picker and (b) turn it into a
 * screen-context layer when the message is sent. The actual entity bodies stay
 * on the server; a mention only names the thing and where to find it.
 */

export type TCopilotMentionKind =
  | "work_item"
  | "page"
  | "module"
  | "cycle"
  | "view"
  | "project"
  | "member"
  | "vault_file";

/** The order the picker lists the kinds in (and groups them by). */
export const COPILOT_MENTION_KIND_ORDER: readonly TCopilotMentionKind[] = [
  "work_item",
  "page",
  "module",
  "cycle",
  "view",
  "project",
  "member",
  "vault_file",
];

export type TCopilotMention = {
  kind: TCopilotMentionKind;
  id: string;
  title: string;
  /** A short identifier shown next to the title, e.g. "OWNIT-12". */
  label?: string;
  /** Compact fields that become the context layer's summary (e.g. identifier,
   * project id, path), never the full body. */
  summary?: Record<string, unknown>;
};

/** The i18n key for a mention kind's picker group label. */
export function mentionKindLabelKey(kind: TCopilotMentionKind): string {
  return `copilot.composer.groups.${kind}`;
}

/**
 * Turn a mention into a screen-context input. Every mention kind maps directly
 * onto an existing context type, and the contextual fields (identifier, project
 * id, path) ride along as the layer's summary so the model can address the
 * entity with its tools.
 */
export function mentionToContextItem(mention: TCopilotMention): TCopilotContextInput {
  const { kind, id, title, summary } = mention;
  return { type: kind, id, title, ...summary };
}

/** A stable identity for a mention, used to deduplicate chips. */
export const mentionKey = (mention: TCopilotMention): string => `${mention.kind}:${mention.id}`;

/** Deduplicate a list of mentions by ``kind:id``, first occurrence wins. */
export function uniqueMentions(mentions: TCopilotMention[]): TCopilotMention[] {
  const seen = new Set<string>();
  const result: TCopilotMention[] = [];
  for (const mention of mentions) {
    const key = mentionKey(mention);
    if (seen.has(key)) continue;
    seen.add(key);
    result.push(mention);
  }
  return result;
}

/**
 * Map an ``entity-search`` response into mentions. The endpoint already returns
 * each entity kind keyed separately; we fold them into a single ordered list
 * (work items, pages, modules, cycles, projects, people) so the picker can
 * render one flat, grouped list.
 */
export function mentionsFromSearchResponse(response: TSearchResponse): TCopilotMention[] {
  const mentions: TCopilotMention[] = [];

  for (const issue of response.issue ?? []) {
    const identifier =
      issue.project__identifier && issue.sequence_id != null
        ? `${issue.project__identifier}-${issue.sequence_id}`
        : undefined;
    mentions.push({
      kind: "work_item",
      id: issue.id,
      title: issue.name,
      label: identifier,
      summary: {
        identifier,
        project_id: issue.project_id,
        state_id: issue.state_id,
      },
    });
  }

  for (const page of response.page ?? []) {
    if (!page.id || !page.name) continue;
    mentions.push({
      kind: "page",
      id: page.id,
      title: page.name,
      summary: { project_ids: page.projects__id },
    });
  }

  for (const module of response.module ?? []) {
    mentions.push({
      kind: "module",
      id: module.id,
      title: module.name,
      label: module.project__identifier,
      summary: { project_id: module.project_id },
    });
  }

  for (const cycle of response.cycle ?? []) {
    mentions.push({
      kind: "cycle",
      id: cycle.id,
      title: cycle.name,
      label: cycle.project__identifier,
      summary: { project_id: cycle.project_id },
    });
  }

  for (const project of response.project ?? []) {
    mentions.push({
      kind: "project",
      id: project.id,
      title: project.name,
      label: project.identifier,
      summary: { identifier: project.identifier },
    });
  }

  for (const member of response.user_mention ?? []) {
    mentions.push({
      kind: "member",
      id: member.member__id,
      title: member.member__display_name,
      summary: { display_name: member.member__display_name },
    });
  }

  return mentions;
}
