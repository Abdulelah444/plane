/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

type EntityKind = "issue" | "module" | "page" | "view";

/** An entity the copilot created or changed, with enough to build a deep link. */
export type CopilotEntityRef = {
  kind: EntityKind;
  /** The entity's own UUID, used in the route path. */
  id: string;
  /** Human label for the chip, e.g. the work-item identifier. */
  label: string;
};

const asString = (value: unknown): string => (typeof value === "string" ? value : "");
const asRecord = (value: unknown): Record<string, unknown> | undefined =>
  value && typeof value === "object" ? (value as Record<string, unknown>) : undefined;

/** Resolve the project UUID to use in deep links. ``ref`` may be a UUID or an
 * identifier (the model passes either); the current route's project is the
 * fallback because the copilot is scoped to the project the user is looking at. */
export function resolveProjectId(
  projectRef: string | undefined,
  routeProjectId: string | undefined,
  getProjectById: (id: string | undefined | null) => { id: string } | undefined,
  getProjectByIdentifier: (identifier: string) => { id: string } | undefined
): string | undefined {
  if (projectRef) {
    const byId = getProjectById(projectRef);
    if (byId) return byId.id;
    const byIdentifier = getProjectByIdentifier(projectRef);
    if (byIdentifier) return byIdentifier.id;
  }
  return routeProjectId;
}

/** The route path to an entity, or undefined when the project id is unknown. */
export function chipHref(
  workspaceSlug: string,
  projectId: string | undefined,
  entity: CopilotEntityRef
): string | undefined {
  if (!projectId) return undefined;
  const base = `/${workspaceSlug}/projects/${projectId}`;
  switch (entity.kind) {
    case "issue":
      return `${base}/issues/${entity.id}`;
    case "module":
      return `${base}/modules/${entity.id}`;
    case "page":
      return `${base}/pages/${entity.id}`;
    case "view":
      return `${base}/views/${entity.id}`;
  }
}

/** A work item from a result record whose ``id`` is the issue UUID. */
function issueRef(record: Record<string, unknown>): CopilotEntityRef | undefined {
  const id = asString(record.id);
  if (!id) return undefined;
  return { kind: "issue", id, label: asString(record.identifier) || asString(record.name) || "Work item" };
}

/** A named module/page/view from a result record. */
function namedRef(kind: EntityKind, record: Record<string, unknown>): CopilotEntityRef | undefined {
  const id = asString(record.id);
  if (!id) return undefined;
  return { kind, id, label: asString(record.name) || kind };
}

const ISSUE_TOOLS = new Set(["create_work_item", "update_work_item", "sticky_to_work_item", "draft_to_work_item"]);
const NAMED_ENTITY_KINDS: Record<string, EntityKind> = {
  create_module: "module",
  update_module: "module",
  create_page: "page",
  update_page: "page",
  duplicate_page: "page",
  create_view: "view",
  update_view: "view",
};

/** Entities a write action's result created or changed, for deep-link chips. */
export function writeResultEntities(tool: string, result: Record<string, unknown>): CopilotEntityRef[] {
  if (ISSUE_TOOLS.has(tool)) {
    const ref = issueRef(result);
    return ref ? [ref] : [];
  }

  if (tool === "create_work_items") {
    const created = result.created;
    if (!Array.isArray(created)) return [];
    return created.flatMap((item) => {
      const ref = issueRef(asRecord(item) ?? {});
      return ref ? [ref] : [];
    });
  }

  if (tool === "create_module") {
    const refs: CopilotEntityRef[] = [];
    const moduleRef = namedRef("module", result);
    if (moduleRef) refs.push(moduleRef);
    const createdItems = result.created_items;
    if (Array.isArray(createdItems)) {
      for (const item of createdItems) {
        const ref = issueRef(asRecord(item) ?? {});
        if (ref) refs.push(ref);
      }
    }
    return refs;
  }

  if (tool === "create_modules") {
    const created = result.created;
    if (!Array.isArray(created)) return [];
    return created.flatMap((item) => {
      const ref = namedRef("module", asRecord(item) ?? {});
      return ref ? [ref] : [];
    });
  }

  const kind = NAMED_ENTITY_KINDS[tool];
  if (kind) {
    const ref = namedRef(kind, result);
    return ref ? [ref] : [];
  }

  return [];
}

/** Work items a read lookup surfaced (``get_work_item`` / ``search_work_items``). */
export function readResultEntities(tool: string, result: Record<string, unknown>): CopilotEntityRef[] {
  if (tool === "get_work_item" || tool === "read_work_item") {
    const ref = issueRef(result);
    return ref ? [ref] : [];
  }
  if (tool === "search_work_items") {
    const items = result.work_items;
    if (!Array.isArray(items)) return [];
    return items.flatMap((item) => {
      const ref = issueRef(asRecord(item) ?? {});
      return ref ? [ref] : [];
    });
  }
  return [];
}

function plural(n: number, noun: string): string {
  return `${n} ${noun}${n === 1 ? "" : "s"}`;
}

/** A fallback summary for result shapes without a bespoke case: reuse its own
 * ``message`` or the clearest count/flag it carries. Returns null when the shape
 * is not recognisable, so the caller can fall back to raw JSON. */
function genericSummary(result: Record<string, unknown>): string | null {
  const label = asString(result.name) || asString(result.title) || asString(result.identifier);

  if (asString(result.message)) return asString(result.message);
  if (result.deleted === true) return `Deleted ${label || "the item"}`;
  if (result.archived === true) return `Archived ${label || "the item"}`;
  if (result.restored === true) return `Restored ${label || "the item"}`;
  if (result.duplicated === true) return `Duplicated ${label || "the item"}`;
  if (result.updated === true) return `Updated ${label || "the item"}`;
  if (Array.isArray(result.updated)) return `Updated ${plural(result.updated.length, "item")}`;
  if (result.linked === true) return `Linked ${label || "the item"}`;
  if (typeof result.added === "number") return `Added ${plural(result.added, "item")}`;
  if (typeof result.removed === "number") return `Removed ${plural(result.removed, "item")}`;
  if (typeof result.marked_read === "number") return `Marked ${plural(result.marked_read, "notification")} read`;
  if (label) return `Changed ${label}`;
  return null;
}

/** One human line for a write action's result, or null when unknown. */
export function summarizeActionResult(tool: string, result: Record<string, unknown>): string | null {
  const identifier = asString(result.identifier);
  const name = asString(result.name);

  switch (tool) {
    case "create_work_item":
    case "draft_to_work_item":
      if (identifier) return `Created ${identifier}${result.warning ? ` · ${asString(result.warning)}` : ""}`;
      return genericSummary(result);
    case "sticky_to_work_item":
      if (identifier) return `Converted a sticky into ${identifier}`;
      return genericSummary(result);
    case "create_work_items": {
      const created = Array.isArray(result.created) ? result.created : [];
      if (asString(result.message)) return asString(result.message);
      if (created.length) return `Created ${plural(created.length, "work item")}`;
      return genericSummary(result);
    }
    case "update_work_item": {
      if (!identifier) return genericSummary(result);
      const fields = Array.isArray(result.updated)
        ? (result.updated.filter((field) => typeof field === "string") as string[]).join(", ")
        : "";
      return `Updated ${identifier}${fields ? ` (${fields})` : ""}`;
    }
    case "update_work_items": {
      const count = typeof result.updated_count === "number" ? result.updated_count : 0;
      const missing = Array.isArray(result.missing) ? result.missing.length : 0;
      const base = `Updated ${plural(count, "work item")}`;
      return missing ? `${base} · ${plural(missing, "item")} not found` : base;
    }
    case "add_work_item_comment":
      return identifier ? `Added a comment to ${identifier}` : genericSummary(result);
    case "add_anchored_comment":
      return identifier ? `Anchored a comment on ${identifier}` : genericSummary(result);
    case "resolve_thread":
      if (!identifier) return genericSummary(result);
      return result.resolved === false ? `Reopened a thread on ${identifier}` : `Resolved a thread on ${identifier}`;
    case "insert_html_block":
      return identifier ? `Inserted a block into ${identifier}` : genericSummary(result);
    case "archive_work_item":
      return identifier ? `Archived ${identifier}` : genericSummary(result);
    case "restore_work_item":
      return identifier ? `Restored ${identifier}` : genericSummary(result);
    case "delete_work_item":
      return identifier ? `Deleted ${identifier}` : genericSummary(result);
    case "archive_work_items": {
      const count = typeof result.archived === "number" ? result.archived : 0;
      const missing = Array.isArray(result.missing) ? result.missing.length : 0;
      const base = `Archived ${plural(count, "work item")}`;
      return missing ? `${base} · ${plural(missing, "item")} not found` : base;
    }
    case "delete_work_items": {
      const count = typeof result.deleted === "number" ? result.deleted : 0;
      const missing = Array.isArray(result.missing) ? result.missing.length : 0;
      const base = `Deleted ${plural(count, "work item")}`;
      return missing ? `${base} · ${plural(missing, "item")} not found` : base;
    }
    case "add_work_items_to_module": {
      const added = typeof result.added === "number" ? result.added : 0;
      const missing = Array.isArray(result.missing) ? result.missing.length : 0;
      const base = `Added ${plural(added, "work item")} to the module`;
      return missing ? `${base} · ${plural(missing, "item")} not found` : base;
    }
    case "add_work_item_relation": {
      const added = typeof result.added === "number" ? result.added : 0;
      return identifier ? `Linked ${plural(added, "related item")} to ${identifier}` : genericSummary(result);
    }
    case "remove_work_item_relation":
      if (!identifier) return genericSummary(result);
      return `Removed a relation${result.related ? ` to ${asString(result.related)}` : ""} from ${identifier}`;
    case "add_work_item_link":
      return identifier ? `Added a link to ${identifier}` : genericSummary(result);
    case "add_work_item_attachment":
      return identifier ? `Attached ${asString(result.attached) || "a file"} to ${identifier}` : genericSummary(result);
    case "add_work_item_reaction":
      if (!identifier) return genericSummary(result);
      return result.created === false ? `${identifier} already has that reaction` : `Added a reaction to ${identifier}`;
    case "remove_work_item_reaction":
      return identifier ? `Removed a reaction from ${identifier}` : genericSummary(result);
    case "add_work_item_subscribers":
      if (!identifier) return genericSummary(result);
      return `Subscribed ${plural(typeof result.added === "number" ? result.added : 0, "member")} to ${identifier}`;
    case "remove_work_item_subscribers":
      if (!identifier) return genericSummary(result);
      return `Removed ${plural(typeof result.removed === "number" ? result.removed : 0, "subscriber")} from ${identifier}`;
    case "create_module":
      if (asString(result.message)) return asString(result.message);
      return name ? `Created module “${name}”` : genericSummary(result);
    case "create_modules": {
      if (asString(result.message)) return asString(result.message);
      const created = Array.isArray(result.created) ? result.created : [];
      if (created.length) return `Created ${plural(created.length, "module")}`;
      return genericSummary(result);
    }
    case "update_module":
      return name ? `Updated module “${name}”` : genericSummary(result);
    case "add_module_link":
      return "Added a link to the module";
    case "remove_module_link":
      return `Removed ${plural(typeof result.removed === "number" ? result.removed : 0, "module link")}`;
    case "remove_work_items_from_module":
      return `Removed ${plural(typeof result.removed === "number" ? result.removed : 0, "work item")} from the module`;
    case "move_work_items": {
      const moved = typeof result.moved === "number" ? result.moved : 0;
      const missing = Array.isArray(result.missing) ? result.missing.length : 0;
      const base = `Moved ${plural(moved, "work item")} to the module`;
      return missing ? `${base} · ${plural(missing, "item")} not found` : base;
    }
    case "restore_module":
      return name ? `Restored module “${name}”` : genericSummary(result);
    case "archive_module":
      return name ? `Archived module “${name}”` : genericSummary(result);
    case "delete_module":
      return name ? `Deleted module “${name}”` : genericSummary(result);
    case "create_view":
      return name ? `Created view “${name}”` : genericSummary(result);
    case "update_view":
      return name ? `Updated view “${name}”` : genericSummary(result);
    case "delete_view":
      return name ? `Deleted view “${name}”` : genericSummary(result);
    case "create_page":
      return name ? `Created page “${name}”` : genericSummary(result);
    case "update_page":
      return name ? `Updated page “${name}”` : genericSummary(result);
    case "duplicate_page":
      return name ? `Duplicated a page as “${name}”` : genericSummary(result);
    case "set_page_lock":
      return result.locked ? "Locked the page" : "Unlocked the page";
    case "set_page_access":
      return `Set page access to ${asString(result.access)}`;
    case "archive_page":
      return name ? `Archived page “${name}”` : genericSummary(result);
    case "delete_page":
      return name ? `Deleted page “${name}”` : genericSummary(result);
    case "restore_page_version":
      return "Restored an earlier version of the page";
    case "append_page_section":
      return `Appended a section${result.heading ? ` “${asString(result.heading)}”` : ""} to the page`;
    case "create_sticky":
      return name ? `Created sticky “${name}”` : "Created a sticky";
    case "update_sticky":
      return "Updated the sticky";
    case "delete_sticky":
      return name ? `Deleted sticky “${name}”` : "Deleted the sticky";
    case "create_quick_link":
      return asString(result.title) ? `Created quick link “${asString(result.title)}”` : "Created a quick link";
    case "update_quick_link":
      return asString(result.title) ? `Updated quick link “${asString(result.title)}”` : "Updated the quick link";
    case "delete_quick_link":
      return asString(result.title) ? `Deleted quick link “${asString(result.title)}”` : "Deleted the quick link";
    case "create_draft":
      return name ? `Saved a draft “${name}”` : "Saved a draft";
    case "update_draft":
      return "Updated the draft";
    case "delete_draft":
      return name ? `Deleted draft “${name}”` : "Deleted the draft";
    default:
      return genericSummary(result);
  }
}
