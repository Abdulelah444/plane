/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/**
 * Target-aware client labels for the copilot's chat.
 *
 * Two surfaces used to name the machine instead of the work. The store pushed
 * fixed English steps ("Proposing a change", "Looking something up") while the
 * server already streamed a specific line per read, and the "looked up" list
 * printed each tool's own name ("move work items", "read page") with no idea
 * of what it touched.
 *
 * These helpers read the call's own arguments — the same object the server puts
 * on ``tool_result`` and on each proposed card — pick the entity the call is
 * about, and render the line from ``@plane/i18n`` with that target composed in
 * ("Moving 3 work items", "Read page").
 *
 * The contract, enforced by ``store/__tests__/copilot-tool-labels.test.ts``:
 * one line, ≤ 100 characters, never a raw UUID, never an underscored tool name,
 * never an unrendered placeholder, and never an exception — a broken label is
 * cosmetic, so it degrades to a plain phrase instead of ending a turn.
 *
 * The event protocol is unchanged: the store builds these from the arguments a
 * ``tool_call_proposed`` / ``plan_proposed`` / ``tool_result`` event already
 * carries.
 */

/** A translator: the ``@plane/i18n`` function the panel already passes around. */
export type TTranslator = (key: string, params?: Record<string, unknown>) => string;

/** One call, as the store records it: the tool and the arguments it ran with. */
export type TCopilotCall = {
  tool?: string | null;
  arguments?: Record<string, unknown> | null;
};

/** What a call is about, for a target-aware label. */
export type TCopilotTarget = {
  /** The entity kind, e.g. ``work_item``; templates live in ``copilot.steps.*_<kind>``. */
  kind: string;
  /** How many of it the call names, when its arguments give a count above one. */
  count?: number;
  /** A name the arguments already carry (a title, a path), never an id. */
  name?: string;
  /** True when the call is a search: ``name`` is then what was searched for. */
  query?: boolean;
};

/** One step line never exceeds this, matching the server's ``STEP_LINE_MAX``. */
const STEP_LINE_MAX = 100;
/** A target's name is shortened to this before it is put into a line. */
const NAME_MAX = 40;
/** A tool name longer than this is cut, so a stray value cannot flood a line. */
const TOOL_MAX = 60;

const UUID_RE = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i;

/**
 * The entity a tool is about, when its name alone does not say it (or says it
 * in a way the keyword scan misreads). A tool not listed is read from its name,
 * see :func:`targetFromTool`.
 */
const TOOL_TARGET_KINDS: Record<string, string> = {
  search_work_items: "work_item",
  get_work_item: "work_item",
  read_work_item: "work_item",
  create_work_items: "work_item",
  update_work_item: "work_item",
  move_work_items: "work_item",
  list_work_item_comments: "comment",
  list_work_item_activity: "work_item",
  list_work_item_versions: "work_item",
  list_work_item_description_versions: "work_item",
  list_archived_work_items: "work_item",
  list_deleted_work_items: "work_item",
  search_pages: "page",
  read_page: "page",
  create_page: "page",
  update_page: "page",
  list_page_versions: "page",
  read_attachment: "attachment",
  add_comment_attachment: "attachment",
  extract_document_structure: "document",
  vault_read_file: "vault_file",
  vault_list: "vault_file",
  vault_search: "vault_file",
  vault_file_info: "vault_file",
  list_templates: "template",
  get_template: "template",
  apply_template: "template",
  list_template_flags: "template",
  fill_empty_sections: "template",
  list_projects: "project",
  get_project_context: "project",
  list_notifications: "notification",
  unread_notifications: "notification",
  get_notification: "notification",
  list_webhooks: "webhook",
  list_webhook_deliveries: "webhook",
  list_threads: "thread",
  reply_to_thread: "thread",
  list_cycles: "cycle",
  get_cycle_progress: "cycle",
  list_modules: "module",
};

/** The entities a generic tool's ``entity`` argument can name. */
const ENTITY_KINDS = new Set([
  "work_item",
  "page",
  "module",
  "cycle",
  "project",
  "view",
  "label",
  "member",
  "comment",
  "intake_item",
  "template",
  "vault_file",
  "notification",
  "webhook",
]);

/** The arguments that can carry a count for each entity kind, most specific first. */
const KIND_COUNT_ARGUMENTS: Record<string, string[]> = {
  work_item: ["work_item_ids", "issue_ids", "items"],
  page: ["page_ids"],
  module: ["module_ids", "module_ids_to_create"],
  cycle: ["cycle_ids"],
  project: ["project_ids"],
  label: ["label_ids"],
  member: ["member_ids", "assignee_ids"],
  comment: ["comment_ids"],
  template: ["template_ids"],
  vault_file: ["paths"],
};

/** A tool name flattened to words: no underscore, no id, no path separators. */
function toolWords(tool: unknown): string {
  try {
    if (typeof tool !== "string") return "";
    const cleaned = tool
      .replace(UUID_RE, " ")
      .replace(/[_./]+/g, " ")
      .replace(/\s+/g, " ")
      .trim()
      .toLowerCase();
    return cleaned.length > TOOL_MAX ? cleaned.slice(0, TOOL_MAX).trimEnd() : cleaned;
  } catch {
    return "";
  }
}

/** The entity a tool is about: its keyword table first, then its own words. */
function targetFromTool(tool: string): string | undefined {
  try {
    const named = TOOL_TARGET_KINDS[tool];
    if (named) return named;
    const words = toolWords(tool);
    if (!words) return undefined;
    if (words.includes("template")) return "template";
    if (words.includes("work item")) return "work_item";
    if (words.includes("page")) return "page";
    if (words.includes("module")) return "module";
    if (words.includes("cycle")) return "cycle";
    if (words.includes("project")) return "project";
    if (words.includes("view")) return "view";
    if (words.includes("comment")) return "comment";
    if (words.includes("label")) return "label";
    if (words.includes("member") || words.includes("assignee")) return "member";
    if (words.includes("notification")) return "notification";
    if (words.includes("webhook")) return "webhook";
    if (words.includes("vault") || words.includes("file") || words.includes("attachment")) return "vault_file";
    return undefined;
  } catch {
    return undefined;
  }
}

/** A free-text value fit for a line: one line, no id, shortened. */
function cleanText(value: unknown): string {
  try {
    if (value === null || value === undefined || typeof value === "object") return "";
    const text = String(value).replace(/\s+/g, " ").trim();
    if (!text || UUID_RE.test(text)) return "";
    return text.length > NAME_MAX ? `${text.slice(0, NAME_MAX - 1).trimEnd()}…` : text;
  } catch {
    return "";
  }
}

/** How many items an argument names: a list counts its entries. */
function countOf(value: unknown): number | undefined {
  try {
    if (Array.isArray(value)) return value.length;
    if (value === null || value === undefined || value === "") return undefined;
    return 1;
  } catch {
    return undefined;
  }
}

/**
 * What a call is about, for a target-aware label, or ``null`` when neither its
 * tool nor its arguments say anything specific.
 */
export function readTarget(call: TCopilotCall | undefined | null): TCopilotTarget | null {
  try {
    if (!call || typeof call !== "object") return null;
    const tool = typeof call.tool === "string" ? call.tool : "";
    const args = call.arguments && typeof call.arguments === "object" ? call.arguments : {};
    const fromTool = targetFromTool(tool);

    // A search names what it looked for, and what it looked through: the
    // count the arguments give is shown, the query itself is the name.
    const query = cleanText(args.query);
    if (query) {
      const target: TCopilotTarget = { kind: fromTool ?? "item", name: query, query: true };
      for (const key of KIND_COUNT_ARGUMENTS[target.kind] ?? []) {
        const count = countOf(args[key]);
        if (count !== undefined && count > 1) {
          target.count = count;
          break;
        }
      }
      return target;
    }

    // A generic tool states its own entity.
    const entity = typeof args.entity === "string" ? args.entity : "";
    const kind = ENTITY_KINDS.has(entity) ? entity : fromTool;
    if (!kind) return null;

    // A count is worth showing only when the call names more than one thing.
    for (const key of KIND_COUNT_ARGUMENTS[kind] ?? []) {
      const count = countOf(args[key]);
      if (count !== undefined && count > 1) return { kind, count };
    }

    // A name the arguments already carry reads better than the bare noun; a
    // path is shortened to its last part, the same way the server's line does.
    for (const key of ["name", "title", "heading"]) {
      const name = cleanText(args[key]);
      if (name) return { kind, name };
    }
    if (typeof args.path === "string") {
      const parts = args.path.split("/").filter(Boolean);
      const name = cleanText(parts[parts.length - 1]);
      if (name) return { kind, name };
    }

    return { kind };
  } catch {
    return null;
  }
}

/**
 * A translator that never raises, and that reports a failed lookup as nothing
 * rather than as its own key. A ``{placeholder}`` left in the text means the
 * template was not filled, which is no label at all.
 */
function say(t: TTranslator | undefined, key: string, params?: Record<string, unknown>): string {
  try {
    if (typeof t !== "function") return "";
    const text = t(key, params);
    if (typeof text !== "string" || text === key || !text.trim()) return "";
    return /\{\s*\w+\s*[,}]/.test(text) ? "" : text;
  } catch {
    return "";
  }
}

/** One step line: one line, no id, never longer than a step may be. */
function clip(text: unknown): string {
  try {
    const cleaned = String(text ?? "")
      .replace(/\s+/g, " ")
      .trim();
    if (!cleaned || UUID_RE.test(cleaned)) return "";
    if (cleaned.length <= STEP_LINE_MAX) return cleaned;
    return `${cleaned.slice(0, STEP_LINE_MAX - 1).trimEnd()}…`;
  } catch {
    return "";
  }
}

/**
 * The label each read tool already has in ``copilot.tools``. Every other tool
 * reads in the panel through ``copilot.step_tools``, which is generated from
 * the actions the server narrates, so the two never drift.
 */
const TOOL_LABEL_KEYS: Record<string, string> = {
  search_work_items: "copilot.tools.searched_work_items",
  get_work_item: "copilot.tools.read_a_work_item",
  list_projects: "copilot.tools.listed_the_projects",
  get_project_context: "copilot.tools.read_the_projects_context",
  search_pages: "copilot.tools.searched_pages",
  read_work_item: "copilot.tools.read_a_work_item",
  read_attachment: "copilot.tools.read_the_attached_file",
  extract_document_structure: "copilot.tools.extracted_the_documents_structure",
  list_work_item_comments: "copilot.tools.read_comments",
  list_threads: "copilot.tools.listed_comment_threads",
  vault_list: "copilot.tools.listed_the_vault",
  vault_search: "copilot.tools.searched_the_vault",
  vault_file_info: "copilot.tools.read_a_vault_files_details",
  vault_read_file: "copilot.tools.read_a_vault_file",
  list_templates: "copilot.tools.listed_templates",
  get_template: "copilot.tools.read_a_template",
  list_template_flags: "copilot.tools.read_a_documents_flags",
  apply_template: "copilot.tools.applied_a_template",
  list_notifications: "copilot.tools.listed_notifications",
  unread_notifications: "copilot.tools.summarised_unread_notifications",
  get_notification: "copilot.tools.read_a_notification",
  list_webhooks: "copilot.tools.listed_webhooks",
  list_webhook_deliveries: "copilot.tools.read_webhook_deliveries",
  list_work_item_activity: "copilot.tools.read_activity_history",
  list_work_item_versions: "copilot.tools.read_version_history",
  list_work_item_description_versions: "copilot.tools.read_description_history",
  restore_work_item_description: "copilot.tools.restored_a_description_version",
  list_archived_work_items: "copilot.tools.listed_archived_work_items",
  list_deleted_work_items: "copilot.tools.listed_deleted_work_items",
  list_page_versions: "copilot.tools.listed_page_versions",
};

/** A tool name cleaned for a lookup: no id, no stray whitespace. */
function toolKey(tool: unknown): string {
  try {
    const name = typeof tool === "string" ? tool.replace(UUID_RE, "").trim() : "";
    return name;
  } catch {
    return "";
  }
}

/**
 * A tool's label in the user's language, e.g. "Moving work items" — never
 * ``move_work_items``. ``fallback`` is what an empty tool name reads as.
 */
export function toolLabel(t: TTranslator | undefined, tool: unknown, fallback = "a step"): string {
  try {
    const name = toolKey(tool);
    if (!name) return fallback;
    // The line the server narrates for this tool (``copilot.step_tools``), which
    // is generated from the same verb/noun vocabulary as the step templates;
    // a tool the client does not know still reads as its own words.
    const key = TOOL_LABEL_KEYS[name];
    return (key ? say(t, key) : "") || say(t, `copilot.step_tools.${name}`) || toolWords(name) || fallback;
  } catch {
    return fallback;
  }
}

/** The target half of a line, e.g. "3 work items", "the page "Renewals"". */
export function targetPhrase(t: TTranslator | undefined, target: TCopilotTarget | null): string {
  try {
    if (!target) return "";
    if (target.query) {
      // "for “renewals” in the work item" — the count is shown when the call
      // searched a set ("for “renewals” in 3 work items").
      const bearing = asTarget(t, { ...target, name: undefined, query: false });
      return (
        say(t, "copilot.steps.search_for", { query: target.name ?? "", target: bearing }) || cleanText(target.name)
      );
    }
    return asTarget(t, target);
  } catch {
    return "";
  }
}

/**
 * A target with whatever article, number or name its caller asks for — the
 * piece between a verb and the end of the line ("the page “Renewals”"). The
 * noun templates are always present for a known kind; an unknown one falls
 * back to the generic noun, so no line ever ends in a bare verb.
 */
function asTarget(t: TTranslator | undefined, target: TCopilotTarget): string {
  try {
    const kind = typeof target.kind === "string" && target.kind ? target.kind : "item";
    // A named target takes the definite phrase; anything else states the bare
    // noun, which is what a line's verb already asks for ("Read page").
    if (target.count === undefined || target.count <= 1) {
      if (target.name) {
        return (
          say(t, `copilot.steps.target_${kind}`, { name: target.name }) ||
          say(t, "copilot.steps.target_item", { name: target.name }) ||
          cleanText(target.name) ||
          bareNoun(t, kind)
        );
      }
      return bareNoun(t, kind);
    }
    return (
      say(t, `copilot.steps.counted_${kind}`, { count: target.count }) ||
      say(t, "copilot.steps.counted_item", { count: target.count }) ||
      `${target.count}`
    );
  } catch {
    return "";
  }
}

/** The bare noun a verb takes, e.g. "page" — what a line without a name reads as. */
function bareNoun(t: TTranslator | undefined, kind: string): string {
  return say(t, `copilot.steps.noun_${kind}`) || say(t, "copilot.steps.noun_item") || "item";
}

/**
 * A step line for one call, e.g. "Read page" or "Looked up 3 work items" —
 * a sentence in the user's language, never a tool's machine name.
 */
export function stepLine(t: TTranslator | undefined, call: TCopilotCall): string {
  // A step is always the tool's plain action + target; there is no generic
  // filler. The gate asserts no caption is ever "Working…" or "looking up".
  const ran = toolLabel(t, call?.tool, "") || toolKey(call?.tool) || "";
  try {
    const tool = toolKey(call?.tool);
    const target = readTarget(call);
    if (!tool && !target) return ran;
    const template = target?.query ? "copilot.steps.reading_search" : "copilot.steps.reading_target";
    // A searched line names what was looked for ("Searched for “renewals” in
    // pages"); a read names the target it resolved ("Looked up 3 work items").
    const phrase = target?.query ? targetPhrase(t, target) : asTarget(t, target ?? { kind: "item" });
    const verb = say(t, template);
    const line = verb && phrase ? say(t, "copilot.steps.step_line", { action: verb, target: phrase }) : "";
    if (clip(line)) return clip(line);
    // The arguments named nothing specific: the narrated line is still a
    // sentence ("Moving work items"), with the action standing on its own.
    const label = toolLabel(t, tool, "");
    if (!label) return ran;
    return clip(say(t, "copilot.steps.reading_a_step", { action: label }) || label) || ran;
  } catch {
    return ran;
  }
}

/**
 * The label for one entry in the "looked up" list, e.g. "read a work item:
 * a page": the tool's action, then the target its arguments name.
 */
export function lookupLabel(t: TTranslator | undefined, call: TCopilotCall): string {
  // Nothing falls back to a generic placeholder: the tool's plain action is the
  // last resort. The coverage gate asserts no caption is ever a filler.
  const fallback = toolLabel(t, call?.tool, "") || toolKey(call?.tool) || "";
  try {
    const label = toolLabel(t, call?.tool, "");
    const phrase = targetPhrase(t, readTarget(call));
    if (label && phrase) {
      const line = say(t, "copilot.steps.lookup_line", { action: label, target: phrase }) || `${label}: ${phrase}`;
      return clip(line) || fallback;
    }
    return label || phrase || fallback;
  } catch {
    return fallback;
  }
}

/**
 * A step the client itself starts (a card proposed, a plan proposed, a decision
 * being applied). ``key`` names one of the ``copilot.steps`` templates; a
 * missing one degrades to the generic "looking something up" line.
 */
export function clientStep(t: TTranslator | undefined, key: string, params?: Record<string, unknown>): string {
  try {
    // An unknown key is a bug, not something to paper over with a filler: return
    // empty and let the caller skip the line rather than show "Working…".
    return clip(say(t, `copilot.steps.${key}`, params));
  } catch {
    return "";
  }
}
