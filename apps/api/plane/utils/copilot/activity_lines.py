# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Activity lines for the tools whose area module does not declare one.

The panel shows one line per step, so a step says what the copilot is doing —
"Reading the module "Tenancy"", "Moving 3 work items to module "Q4"" — and
never the machine name of a tool ("Reading add work items to module") or the
id it was handed. A line is one English sentence, no longer than
:data:`plane.utils.copilot._helpers.STEP_LINE_MAX`, and it must never raise:
a cosmetic line is not a reason to end a turn.

Two rules hold for every label here, and ``test_ai_copilot_activity_lines``
enforces them for the whole registry, not only this file:

1. it names its target through a noun helper (``_noun``, ``_many``,
   ``_reference_name``), so a missing name degrades to "a page", never to
   ``7dad219a-…``;
2. it reads ``args`` defensively — a model can send a list where a string was
   asked for, and a label still has to come out.

The area modules keep the lines that ship next to the tool they describe; this
module simply gathers the rest in one place, so the whole set can be read and
reviewed together.
"""

from __future__ import annotations

from plane.utils.copilot._helpers import (
    _REFERENCE_NOUNS,
    _clean_step_text,
    _count,
    _created,
    _is_uuid,
    _many,
    _noun,
    _reference_name,
    _section_phrase,
    _step_line,
)

# The paged-read suffix, e.g. ", part 2 of 5". Reads that can be paged use it;
# a write never can.
_PARTS = ", part {index} of {total}"
# "work items" is the one noun a line says bare ("Moving work items"), never
# "a work item", because the arguments name a set the count makes explicit.
_WORK_ITEMS = "work items"


def _paged(text: str, index, total) -> str:
    """:func:`_step_line`, with "part N of M" when a read is paged."""
    try:
        paged = text + (_PARTS.format(index=index, total=total) if total > 1 else "")
    except Exception:  # noqa: BLE001 - a label must never raise
        paged = text
    return _step_line(paged)


def _labelled(tool: str, text) -> str:
    """A write step line: one English sentence, never the tool's machine name.

    A write is never paged, so it carries no suffix. An empty label falls back
    to "Running <tool>" with the underscores taken out, which is still a
    sentence and still free of a machine name.
    """
    try:
        line = _step_line(text) if isinstance(text, str) else ""
        if not line:
            line = f"Running {tool.replace('_', ' ')}"
    except Exception:  # noqa: BLE001 - a label must never raise
        line = "Running a step"
    return line


def _arg(args, *keys) -> str:
    """The first non-empty text value among ``keys``; ``""`` when none."""
    try:
        args = args if isinstance(args, dict) else {}
        for key in keys:
            found = _clean_step_text(args.get(key))
            if found:
                return found
        return ""
    except Exception:  # noqa: BLE001 - a label must never raise
        return ""


def _list(args, key) -> list:
    """A list argument, tolerating a single value where a list was asked for."""
    try:
        value = (args if isinstance(args, dict) else {}).get(key)
        if isinstance(value, (list, tuple)):
            return [item for item in value if item not in (None, "")]
        return [] if value in (None, "") else [value]
    except Exception:  # noqa: BLE001 - a label must never raise
        return []


def _target_id(args, *keys) -> str:
    """The id an argument names, as text: cheap checks only, never a lookup."""
    try:
        args = args if isinstance(args, dict) else {}
        for key in keys:
            value = args.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    except Exception:  # noqa: BLE001 - a label must never raise
        pass
    return ""


# ---------------------------------------------------------------------------
# agents: agent rules
# ---------------------------------------------------------------------------


def _agent_rule_label(args) -> str:
    return _noun("agent rule", _arg(args, "name", "rule_id"))


def _line_create_agent_rule(args, index, total):
    return _labelled("create_agent_rule", f"Creating {_agent_rule_label(args)}")


def _line_update_agent_rule(args, index, total):
    return _labelled("update_agent_rule", f"Changing {_agent_rule_label(args)}")


def _line_delete_agent_rule(args, index, total):
    return _labelled("delete_agent_rule", f"Deleting {_agent_rule_label(args)}")


def _line_pause_agent_rule(args, index, total):
    try:
        enabled = (args if isinstance(args, dict) else {}).get("enabled")
    except Exception:  # noqa: BLE001
        enabled = None
    verb = "Resuming" if enabled is True else "Pausing"
    return _labelled("pause_agent_rule", f"{verb} {_agent_rule_label(args)}")


# ---------------------------------------------------------------------------
# comments: threads on a work item
# ---------------------------------------------------------------------------


def _line_add_anchored_comment(args, index, total):
    return _labelled("add_anchored_comment", f"Commenting on {_noun('comment', _arg(args, 'quoted_text'))}")


def _line_add_comment_attachment(args, index, total):
    return _labelled("add_comment_attachment", "Attaching a file to a comment")


def _line_add_work_item_comment(args, index, total):
    return _labelled("add_work_item_comment", f"Replying in {_noun('thread', _arg(args, 'parent_id'))}")


def _comment_label(args) -> str:
    return _noun("comment", _arg(args, "comment_id"))


def _line_edit_work_item_comment(args, index, total):
    return _labelled("edit_work_item_comment", f"Editing {_comment_label(args)}")


def _line_delete_work_item_comment(args, index, total):
    return _labelled("delete_work_item_comment", f"Deleting {_comment_label(args)}")


def _line_add_work_item_comment_reaction(args, index, total):
    return _labelled("add_work_item_comment_reaction", f'Reacting "{_arg(args, "reaction") or "👍"}" to a comment')


def _line_remove_work_item_comment_reaction(args, index, total):
    return _labelled("remove_work_item_comment_reaction", f'Removing "{_arg(args, "reaction") or "👍"}" from a comment')


def _line_resolve_thread(args, index, total):
    try:
        resolve = (args if isinstance(args, dict) else {}).get("resolve", True)
    except Exception:  # noqa: BLE001
        resolve = True
    verb = "Resolving" if resolve is not False else "Reopening"
    return _labelled("resolve_thread", f"{verb} {_noun('thread', _arg(args, 'thread_id'))}")


# ---------------------------------------------------------------------------
# cycles
# ---------------------------------------------------------------------------


def _cycle_label(args) -> str:
    return _noun("cycle", _arg(args, "name", "cycle_id"))


def _line_add_work_items_to_cycle(args, index, total):
    return _labelled("add_work_items_to_cycle", f"Adding {_WORK_ITEMS} to {_cycle_label(args)}")


def _line_remove_work_items_from_cycle(args, index, total):
    return _labelled("remove_work_items_from_cycle", f"Removing {_WORK_ITEMS} from {_cycle_label(args)}")


def _line_archive_cycle(args, index, total):
    return _labelled("archive_cycle", f"Archiving {_cycle_label(args)}")


def _line_restore_cycle(args, index, total):
    return _labelled("restore_cycle", f"Restoring {_cycle_label(args)}")


def _line_create_cycle(args, index, total):
    return _labelled("create_cycle", f"Creating {_cycle_label(args)}")


def _line_update_cycle(args, index, total):
    return _labelled("update_cycle", f"Updating {_cycle_label(args)}")


def _line_get_cycle_progress(args, index, total):
    return _paged(f"Reading the progress of {_cycle_label(args)}", index, total)


def _line_transfer_unfinished_work(args, index, total):
    target = _noun("cycle", _arg(args, "new_cycle_id"))
    return _labelled("transfer_unfinished_work", f"Moving unfinished work to {target}")


# ---------------------------------------------------------------------------
# exports
# ---------------------------------------------------------------------------


def _line_export_work_items(args, index, total):
    provider = _arg(args, "provider") or "an export"
    scope = _arg(args, "query")
    projects = _count(_list(args, "project_ids"))
    where = f" from {projects} projects" if projects > 1 else ""
    text = f"Exporting work items to {provider}{where}"
    return _labelled("export_work_items", f'{text} matching "{scope}"' if scope else text)


# ---------------------------------------------------------------------------
# intake
# ---------------------------------------------------------------------------


def _intake_label(args) -> str:
    return _noun("intake item", _arg(args, "title", "name", "intake_item_id"))


def _line_accept_intake_item(args, index, total):
    return _labelled("accept_intake_item", f"Accepting {_intake_label(args)}")


def _line_decline_intake_item(args, index, total):
    return _labelled("decline_intake_item", f"Declining {_intake_label(args)}")


def _line_snooze_intake_item(args, index, total):
    return _labelled("snooze_intake_item", f"Snoozing {_intake_label(args)}")


def _line_mark_intake_duplicate(args, index, total):
    original = _arg(args, "duplicate_of")
    duplicate_of = original or "another item"
    return _labelled("mark_intake_duplicate", f"Marking {_intake_label(args)} as a duplicate of {duplicate_of}")


# ---------------------------------------------------------------------------
# memory
# ---------------------------------------------------------------------------


def _line_remember(args, index, total):
    text = _arg(args, "text")
    return _labelled("remember", f'Saving a memory: "{text}"' if text else "Saving a memory")


def _line_forget(args, index, total):
    text = _arg(args, "text") or _arg(args, "memory_id")
    return _labelled("forget", f'Forgetting the memory "{text}"' if text else "Forgetting a memory")


# ---------------------------------------------------------------------------
# modules
# ---------------------------------------------------------------------------


def _module_label(args) -> str:
    return _noun("module", _arg(args, "name", "module_id"))


def _line_create_module(args, index, total):
    # One created module is named ("Creating module "Tenancy""), not "the" it.
    name = _arg(args, "name")
    return _labelled("create_module", f'Creating module "{name}"' if name else "Creating a module")


def _line_create_modules(args, index, total):
    count = _count(_list(args, "items"))
    return _labelled("create_modules", f"Creating {count} modules" if count else "Creating modules")


def _line_update_module(args, index, total):
    return _labelled("update_module", f"Updating {_module_label(args)}")


def _line_archive_module(args, index, total):
    return _labelled("archive_module", f"Archiving {_module_label(args)}")


def _line_restore_module(args, index, total):
    return _labelled("restore_module", f"Restoring {_module_label(args)}")


def _line_delete_module(args, index, total):
    return _labelled("delete_module", f"Deleting {_module_label(args)}")


def _line_add_work_items_to_module(args, index, total):
    return _labelled("add_work_items_to_module", f"Adding {_WORK_ITEMS} to {_module_label(args)}")


def _line_remove_work_items_from_module(args, index, total):
    return _labelled("remove_work_items_from_module", f"Removing {_WORK_ITEMS} from {_module_label(args)}")


def _line_add_module_link(args, index, total):
    # 'Adding the link "Designs" to the module'; with no name, "a link".
    link = _arg(args, "title", "url")
    phrase = f'the link "{link}"' if link else "a link"
    return _labelled("add_module_link", f"Adding {phrase} to {_module_label(args)}")


def _line_remove_module_link(args, index, total):
    link = _arg(args, "url", "link_id")
    phrase = f'the link "{link}"' if link else "a link"
    return _labelled("remove_module_link", f"Removing {phrase} from {_module_label(args)}")


def _line_get_module_page(args, index, total):
    return _paged(f"Reading the page of {_module_label(args)}", index, total)


def _line_create_module_page(args, index, total):
    return _labelled("create_module_page", f"Creating the page of {_module_label(args)}")


def _line_link_module_page(args, index, total):
    return _labelled("link_module_page", f"Linking a page to {_module_label(args)}")


def _line_unlink_module_page(args, index, total):
    return _labelled("unlink_module_page", f"Unlinking the page from {_module_label(args)}")


def _line_move_work_items(args, index, total):
    source = _noun("module", _arg(args, "source_module_id"))
    target = _noun("module", _arg(args, "target_module_id"))
    return _labelled("move_work_items", f"Moving {_WORK_ITEMS} from {source} to {target}")


def _line_move_work_items_to_project(args, index, total):
    target = _noun("project", _arg(args, "target_project_id"))
    return _labelled("move_work_items_to_project", f"Moving {_WORK_ITEMS} to {target}")


# ---------------------------------------------------------------------------
# notifications
# ---------------------------------------------------------------------------


def _line_archive_notification(args, index, total):
    return _labelled("archive_notification", "Archiving a notification")


def _line_unarchive_notification(args, index, total):
    return _labelled("unarchive_notification", "Restoring a notification")


def _line_mark_notification_read(args, index, total):
    return _labelled("mark_notification_read", "Marking a notification as read")


def _line_mark_all_notifications_read(args, index, total):
    return _labelled("mark_all_notifications_read", "Marking every notification as read")


def _line_snooze_notification(args, index, total):
    until = _arg(args, "snoozed_till")
    line = f"Snoozing a notification until {until}" if until else "Snoozing a notification"
    return _labelled("snooze_notification", line)


# ---------------------------------------------------------------------------
# pages: comments, body, access
# ---------------------------------------------------------------------------


def _page_label(args) -> str:
    raw = _target_id(args, "page_id")
    if raw and _is_uuid(raw):
        name = _reference_name("page", raw)
        if name != _REFERENCE_NOUNS["page"]:
            return _noun("page", name)
    return _noun("page", raw if raw and not _is_uuid(raw) else None)


def _line_add_page_comment(args, index, total):
    return _labelled("add_page_comment", f"Commenting on {_page_label(args)}{_section_phrase(args, 'section')}")


def _line_delete_page_comment(args, index, total):
    return _labelled("delete_page_comment", f"Deleting {_noun('comment', _arg(args, 'comment_id'))}")


def _line_edit_page_comment(args, index, total):
    return _labelled("edit_page_comment", f"Editing {_noun('comment', _arg(args, 'comment_id'))}")


def _line_set_page_comment_resolved(args, index, total):
    try:
        resolve = (args if isinstance(args, dict) else {}).get("resolve", True)
    except Exception:  # noqa: BLE001
        resolve = True
    verb = "Resolving" if resolve is not False else "Reopening"
    return _labelled("set_page_comment_resolved", f"{verb} {_noun('thread', _arg(args, 'thread_id'))}")


def _line_append_page_section(args, index, total):
    heading = _arg(args, "heading")
    section = f'section "{heading}"' if heading else "a section"
    return _labelled("append_page_section", f"Adding {section} to {_page_label(args)}")


def _line_attach_file_to_page(args, index, total):
    return _labelled("attach_file_to_page", f"Attaching a file to {_page_label(args)}")


def _line_archive_page(args, index, total):
    return _labelled("archive_page", f"Archiving {_page_label(args)}")


def _line_delete_page(args, index, total):
    return _labelled("delete_page", f"Deleting {_page_label(args)}")


def _line_duplicate_page(args, index, total):
    return _labelled("duplicate_page", f"Duplicating {_page_label(args)}")


def _line_update_page(args, index, total):
    return _labelled("update_page", f"Updating {_page_label(args)}")


def _line_create_page(args, index, total):
    return _labelled("create_page", f"Creating {_created('page', _arg(args, 'name'))}")


def _line_set_page_access(args, index, total):
    # The access word is a bare enum ("public", "private"); without it the line
    # must still be a sentence, so the verb carries the meaning instead.
    access = _arg(args, "access")
    line = f"Changing the access of {_page_label(args)}" if not access else f"Making {_page_label(args)} {access}"
    return _labelled("set_page_access", line)


def _line_set_page_lock(args, index, total):
    try:
        locked = (args if isinstance(args, dict) else {}).get("locked", True)
    except Exception:  # noqa: BLE001
        locked = True
    verb = "Locking" if locked is not False else "Unlocking"
    return _labelled("set_page_lock", f"{verb} {_page_label(args)}")


def _line_restore_page_version(args, index, total):
    return _labelled("restore_page_version", f"Restoring an earlier version of {_page_label(args)}")


# ---------------------------------------------------------------------------
# personal: drafts, stickies, quick links
# ---------------------------------------------------------------------------


def _line_create_draft(args, index, total):
    return _labelled("create_draft", f"Creating {_created('draft', _arg(args, 'name'))}")


def _line_update_draft(args, index, total):
    return _labelled("update_draft", f"Updating {_noun('draft', _arg(args, 'name', 'draft_id'))}")


def _line_delete_draft(args, index, total):
    return _labelled("delete_draft", f"Deleting {_noun('draft', _arg(args, 'draft_id'))}")


def _line_draft_to_work_item(args, index, total):
    return _labelled("draft_to_work_item", f"Turning {_noun('draft', _arg(args, 'name', 'draft_id'))} into a work item")


def _line_create_sticky(args, index, total):
    return _labelled("create_sticky", f"Creating {_created('sticky', _arg(args, 'name'))}")


def _line_update_sticky(args, index, total):
    return _labelled("update_sticky", f"Updating {_noun('sticky', _arg(args, 'name', 'sticky_id'))}")


def _line_delete_sticky(args, index, total):
    return _labelled("delete_sticky", f"Deleting {_noun('sticky', _arg(args, 'sticky_id'))}")


def _line_sticky_to_work_item(args, index, total):
    sticky = _noun("sticky", _arg(args, "name", "sticky_id"))
    return _labelled("sticky_to_work_item", f"Turning {sticky} into a work item")


def _line_create_quick_link(args, index, total):
    return _labelled("create_quick_link", f"Creating {_created('quick link', _arg(args, 'title'))}")


def _line_update_quick_link(args, index, total):
    return _labelled("update_quick_link", f"Updating {_noun('quick link', _arg(args, 'title', 'quick_link_id'))}")


def _line_delete_quick_link(args, index, total):
    return _labelled("delete_quick_link", f"Deleting {_noun('quick link', _arg(args, 'quick_link_id'))}")


# ---------------------------------------------------------------------------
# projects and members
# ---------------------------------------------------------------------------


def _project_label(args) -> str:
    """The project a write touches: its name, or its identifier (PROJ), by lookup."""
    raw = _target_id(args, "project_id")
    name = _arg(args, "name")
    if name:
        return _noun("project", name)
    if raw and _is_uuid(raw):
        resolved = _reference_name("project", raw, "identifier")
        if resolved != _REFERENCE_NOUNS["project"]:
            return _noun("project", resolved)
        return _noun("project", None)
    return _noun("project", raw)


def _people(count: int) -> str:
    return f"{count} people" if count else "people"


def _line_add_project_members(args, index, total):
    count = _count(_list(args, "members"))
    added = f"{count} members" if count else "members"
    return _labelled("add_project_members", f"Adding {added} to {_project_label(args)}")


def _line_invite_project_members(args, index, total):
    count = _count(_list(args, "emails")) + _count(_list(args, "members"))
    return _labelled("invite_project_members", f"Inviting {_people(count)} to {_project_label(args)}")


def _line_remove_project_members(args, index, total):
    count = _count(_list(args, "member_ids"))
    removed = f"{count} members" if count else "members"
    return _labelled("remove_project_members", f"Removing {removed} from {_project_label(args)}")


def _line_change_project_member_role(args, index, total):
    role = _arg(args, "role")
    member = _noun("member", _arg(args, "member_id"))
    line = f"Making {member} {role}" if role else f"Changing the role of {member}"
    return _labelled("change_project_member_role", line)


def _line_archive_project(args, index, total):
    return _labelled("archive_project", f"Archiving {_project_label(args)}")


def _line_restore_project(args, index, total):
    return _labelled("restore_project", f"Restoring {_project_label(args)}")


def _line_update_project(args, index, total):
    return _labelled("update_project", f"Updating {_project_label(args)}")


def _line_create_project(args, index, total):
    name = _arg(args, "name")
    identifier = _arg(args, "identifier")
    label = f"{name} ({identifier})" if name and identifier else (name or identifier)
    return _labelled("create_project", f'Creating the project "{label}"' if label else "Creating a project")


# ---------------------------------------------------------------------------
# settings: labels, states, estimate points
# ---------------------------------------------------------------------------


def _line_create_label(args, index, total):
    return _labelled("create_label", f"Creating {_created('label', _arg(args, 'name'))}")


def _line_update_label(args, index, total):
    return _labelled("update_label", f"Updating {_noun('label', _arg(args, 'name', 'label_id'))}")


def _line_delete_label(args, index, total):
    raw = _target_id(args, "label_id")
    name = _reference_name("label", raw) if raw and _is_uuid(raw) else raw
    return _labelled("delete_label", f"Deleting {_noun('label', None if name == _REFERENCE_NOUNS['label'] else name)}")


def _line_create_state(args, index, total):
    return _labelled("create_state", f"Creating {_created('state', _arg(args, 'name'))}")


def _line_update_state(args, index, total):
    return _labelled("update_state", f"Updating {_noun('state', _arg(args, 'name', 'state_id'))}")


def _line_delete_state(args, index, total):
    raw = _target_id(args, "state_id")
    name = _reference_name("state", raw) if raw and _is_uuid(raw) else raw
    return _labelled("delete_state", f"Deleting {_noun('state', None if name == _REFERENCE_NOUNS['state'] else name)}")


def _estimate_point_label(args) -> str:
    # An estimate point is identified by its key ("3"), not by a UUID.
    return _noun("estimate point", _arg(args, "key", "value", "estimate_point_id"))


def _line_create_estimate_point(args, index, total):
    return _labelled("create_estimate_point", f"Adding {_estimate_point_label(args)} to the estimate")


def _line_update_estimate_point(args, index, total):
    return _labelled("update_estimate_point", f"Updating {_estimate_point_label(args)}")


# ---------------------------------------------------------------------------
# templates: sections, application, generation
# ---------------------------------------------------------------------------


def _template_label(args) -> str:
    return _noun("template", _arg(args, "name", "template_id"))


def _section_label(args) -> str:
    return _noun("template section", _arg(args, "heading", "section_key", "section_id"))


def _line_delete_template(args, index, total):
    return _labelled("delete_template", f"Deleting {_noun('template', _arg(args, 'name', 'template_id'))}")


def _line_add_template_section(args, index, total):
    return _labelled("add_template_section", f"Adding {_section_label(args)} to {_template_label(args)}")


def _line_update_template_section(args, index, total):
    return _labelled("update_template_section", f"Updating {_section_label(args)}")


def _line_delete_template_section(args, index, total):
    return _labelled("delete_template_section", f"Deleting {_section_label(args)}")


def _line_reorder_template_sections(args, index, total):
    count = _count(_list(args, "order"))
    return _labelled("reorder_template_sections", f"Reordering {_many(count, 'section')} of {_template_label(args)}")


def _line_regenerate_template_section(args, index, total):
    section = _noun("section", _arg(args, "section_key"))
    return _labelled("regenerate_template_section", f"Rewriting {section} with the model")


def _line_apply_template(args, index, total):
    kind = _arg(args, "target_kind") or "document"
    target = _noun(kind, _arg(args, "name", "target_id"))
    return _labelled("apply_template", f"Applying {_template_label(args)} to {target}")


def _line_apply_template_to_many(args, index, total):
    count = _count(_list(args, "identifiers"))
    scope = f" to {count} work items" if count else ""
    return _labelled("apply_template_to_many", f"Applying {_template_label(args)}{scope}")


def _line_convert_to_template(args, index, total):
    kind = _arg(args, "target_kind") or "work item"
    target = _noun(kind, _arg(args, "target_id"))
    return _labelled("convert_to_template", f"Turning {target} into a template")


def _line_convert_to_template_to_many(args, index, total):
    count = _count(_list(args, "identifiers"))
    converted = f"{count} work items" if count else "work items"
    return _labelled("convert_to_template_to_many", f"Turning {converted} into a template")


def _line_create_document_from_template(args, index, total):
    kind = _arg(args, "target_kind") or "work item"
    name = _arg(args, "name")
    created = f' "{name}"' if name else f" with {_template_label(args)}"
    return _labelled("create_document_from_template", f"Creating a {kind}{created}")


def _line_fill_empty_sections(args, index, total):
    return _labelled("fill_empty_sections", f"Filling the empty sections of {_template_label(args)}")


def _line_edit_template_card(args, index, total):
    value = _arg(args, "value")
    return _labelled("edit_template_card", f'Setting {_noun("field", _arg(args, "field"))} to "{value}"')


def _line_edit_template_row(args, index, total):
    value = _arg(args, "value")
    return _labelled("edit_template_row", f'Setting {_noun("column", _arg(args, "column"))} to "{value}"')


# ---------------------------------------------------------------------------
# vault
# ---------------------------------------------------------------------------


def _line_vault_create_folder(args, index, total):
    # The path already names the folder: "Creating the vault folder "Specs"".
    path = _arg(args, "path")
    line = f'Creating the vault folder "{path}"' if path else "Creating a vault folder"
    return _labelled("vault_create_folder", line)


def _line_vault_delete(args, index, total):
    return _labelled("vault_delete", f"Deleting {_noun('vault path', _arg(args, 'path'))}")


def _line_vault_move(args, index, total):
    path = _noun("vault path", _arg(args, "path"))
    return _labelled("vault_move", f"Moving {path} to {_noun('folder', _arg(args, 'folder'))}")


def _line_vault_rename(args, index, total):
    new_name = _arg(args, "new_name")
    renamed = f'to "{new_name}"' if new_name else "to a new name"
    return _labelled("vault_rename", f"Renaming {_noun('vault path', _arg(args, 'path'))} {renamed}")


def _line_vault_save_file(args, index, total):
    return _labelled("vault_save_file", f"Saving {_noun('file', _arg(args, 'name'))} to the Vault")


# ---------------------------------------------------------------------------
# views
# ---------------------------------------------------------------------------


def _view_label(args) -> str:
    return _noun("view", _arg(args, "name", "view_id"))


def _line_create_view(args, index, total):
    return _labelled("create_view", f"Creating {_view_label(args)}")


def _line_update_view(args, index, total):
    return _labelled("update_view", f"Updating {_view_label(args)}")


def _line_delete_view(args, index, total):
    return _labelled("delete_view", f"Deleting {_view_label(args)}")


# ---------------------------------------------------------------------------
# visuals
# ---------------------------------------------------------------------------


def _line_insert_html_block(args, index, total):
    target = _noun("work item", _arg(args, "identifier"))
    return _labelled("insert_html_block", f"Placing an HTML block in {target}")


# ---------------------------------------------------------------------------
# webhooks
# ---------------------------------------------------------------------------


def _webhook_label(args) -> str:
    return _noun("webhook", _arg(args, "url", "webhook_id"))


def _line_create_webhook(args, index, total):
    return _labelled("create_webhook", f"Adding {_webhook_label(args)}")


def _line_update_webhook(args, index, total):
    return _labelled("update_webhook", f"Updating {_webhook_label(args)}")


def _line_delete_webhook(args, index, total):
    return _labelled("delete_webhook", f"Deleting {_webhook_label(args)}")


def _line_enable_webhook(args, index, total):
    return _labelled("enable_webhook", f"Turning on {_webhook_label(args)}")


def _line_disable_webhook(args, index, total):
    return _labelled("disable_webhook", f"Turning off {_webhook_label(args)}")


# ---------------------------------------------------------------------------
# work items
# ---------------------------------------------------------------------------


def _work_item_label(args) -> str:
    """The work item a line names: its identifier, never its UUID."""
    raw = _target_id(args, "identifier")
    if raw and _is_uuid(raw):
        resolved = _reference_name("work_item", raw, "identifier")
        return resolved if resolved != _REFERENCE_NOUNS["work_item"] else "the work item"
    return _noun("work item", raw)


def _items_label(args) -> str:
    """A set of work items: an identifier for one, a count for many."""
    count = _count(_list(args, "identifiers"))
    return _work_item_label(args) if not count or count == 1 else f"{count} work items"


def _line_create_work_item(args, index, total):
    return _labelled("create_work_item", f"Creating {_created('work item', _arg(args, 'name'))}")


def _line_create_work_items(args, index, total):
    count = _count(_list(args, "items"))
    return _labelled("create_work_items", f"Creating {count} work items" if count else "Creating work items")


def _line_create_work_items_from_table(args, index, total):
    return _labelled("create_work_items_from_table", f"Creating work items from a table in {_work_item_label(args)}")


def _line_update_work_item(args, index, total):
    return _labelled("update_work_item", f"Updating {_work_item_label(args)}")


def _line_update_work_items(args, index, total):
    count = _count(_list(args, "identifiers"))
    return _labelled("update_work_items", f"Updating {count} work items" if count else "Updating a set of work items")


def _line_archive_work_item(args, index, total):
    return _labelled("archive_work_item", f"Archiving {_work_item_label(args)}")


def _line_archive_work_items(args, index, total):
    return _labelled("archive_work_items", f"Archiving {_items_label(args)}")


def _line_delete_work_item(args, index, total):
    return _labelled("delete_work_item", f"Deleting {_work_item_label(args)}")


def _line_delete_work_items(args, index, total):
    return _labelled("delete_work_items", f"Deleting {_items_label(args)}")


def _line_restore_work_item(args, index, total):
    return _labelled("restore_work_item", f"Restoring {_work_item_label(args)}")


def _line_add_work_item_attachment(args, index, total):
    return _labelled("add_work_item_attachment", f"Attaching a file to {_work_item_label(args)}")


def _line_add_work_item_link(args, index, total):
    link = _noun("link", _arg(args, "title", "url"))
    return _labelled("add_work_item_link", f"Adding {link} to {_work_item_label(args)}")


def _line_add_work_item_reaction(args, index, total):
    reaction = _arg(args, "reaction") or "👍"
    return _labelled("add_work_item_reaction", f'Reacting "{reaction}" to {_work_item_label(args)}')


def _line_remove_work_item_reaction(args, index, total):
    reaction = _arg(args, "reaction") or "👍"
    return _labelled("remove_work_item_reaction", f'Removing "{reaction}" from {_work_item_label(args)}')


def _line_add_work_item_relation(args, index, total):
    kind = _arg(args, "relation_type").replace("_", " ")
    count = _count(_list(args, "identifiers"))
    linked = f"{count} work items" if count else "work items"
    item = _work_item_label(args)
    line = f"Linking {item} to {linked} ({kind})" if kind else f"Linking {item} to {linked}"
    return _labelled("add_work_item_relation", line)


def _line_remove_work_item_relation(args, index, total):
    count = _count(_list(args, "pairs")) or _count(_list(args, "related_identifier"))
    removed = f"{count} work items" if count else "a work item relation"
    return _labelled("remove_work_item_relation", f"Removing {removed}")


def _line_add_work_item_subscribers(args, index, total):
    count = _count(_list(args, "user_ids"))
    added = f"{count} members" if count else "members"
    return _labelled("add_work_item_subscribers", f"Adding {added} as subscribers")


def _line_remove_work_item_subscribers(args, index, total):
    count = _count(_list(args, "user_ids"))
    removed = f"{count} members" if count else "members"
    return _labelled("remove_work_item_subscribers", f"Removing {removed} as subscribers")


# Every label by tool name. The registry looks each tool up here when its area
# module does not declare an activity line of its own; the coverage test fails
# if a registered tool is in neither place.
LINES = {
    # agents
    "create_agent_rule": _line_create_agent_rule,
    "update_agent_rule": _line_update_agent_rule,
    "delete_agent_rule": _line_delete_agent_rule,
    "pause_agent_rule": _line_pause_agent_rule,
    # comments
    "add_anchored_comment": _line_add_anchored_comment,
    "add_comment_attachment": _line_add_comment_attachment,
    "add_work_item_comment": _line_add_work_item_comment,
    "edit_work_item_comment": _line_edit_work_item_comment,
    "delete_work_item_comment": _line_delete_work_item_comment,
    "add_work_item_comment_reaction": _line_add_work_item_comment_reaction,
    "remove_work_item_comment_reaction": _line_remove_work_item_comment_reaction,
    "resolve_thread": _line_resolve_thread,
    # cycles
    "add_work_items_to_cycle": _line_add_work_items_to_cycle,
    "remove_work_items_from_cycle": _line_remove_work_items_from_cycle,
    "archive_cycle": _line_archive_cycle,
    "restore_cycle": _line_restore_cycle,
    "create_cycle": _line_create_cycle,
    "update_cycle": _line_update_cycle,
    "get_cycle_progress": _line_get_cycle_progress,
    "transfer_unfinished_work": _line_transfer_unfinished_work,
    # exports
    "export_work_items": _line_export_work_items,
    # intake
    "accept_intake_item": _line_accept_intake_item,
    "decline_intake_item": _line_decline_intake_item,
    "snooze_intake_item": _line_snooze_intake_item,
    "mark_intake_duplicate": _line_mark_intake_duplicate,
    # memory
    "remember": _line_remember,
    "forget": _line_forget,
    # modules
    "create_module": _line_create_module,
    "create_modules": _line_create_modules,
    "update_module": _line_update_module,
    "archive_module": _line_archive_module,
    "restore_module": _line_restore_module,
    "delete_module": _line_delete_module,
    "add_work_items_to_module": _line_add_work_items_to_module,
    "remove_work_items_from_module": _line_remove_work_items_from_module,
    "add_module_link": _line_add_module_link,
    "remove_module_link": _line_remove_module_link,
    "get_module_page": _line_get_module_page,
    "create_module_page": _line_create_module_page,
    "link_module_page": _line_link_module_page,
    "unlink_module_page": _line_unlink_module_page,
    "move_work_items": _line_move_work_items,
    "move_work_items_to_project": _line_move_work_items_to_project,
    # notifications
    "archive_notification": _line_archive_notification,
    "unarchive_notification": _line_unarchive_notification,
    "mark_notification_read": _line_mark_notification_read,
    "mark_all_notifications_read": _line_mark_all_notifications_read,
    "snooze_notification": _line_snooze_notification,
    # pages
    "add_page_comment": _line_add_page_comment,
    "edit_page_comment": _line_edit_page_comment,
    "delete_page_comment": _line_delete_page_comment,
    "set_page_comment_resolved": _line_set_page_comment_resolved,
    "append_page_section": _line_append_page_section,
    "attach_file_to_page": _line_attach_file_to_page,
    "archive_page": _line_archive_page,
    "delete_page": _line_delete_page,
    "duplicate_page": _line_duplicate_page,
    "update_page": _line_update_page,
    "create_page": _line_create_page,
    "set_page_access": _line_set_page_access,
    "set_page_lock": _line_set_page_lock,
    "restore_page_version": _line_restore_page_version,
    # personal
    "create_draft": _line_create_draft,
    "update_draft": _line_update_draft,
    "delete_draft": _line_delete_draft,
    "draft_to_work_item": _line_draft_to_work_item,
    "create_sticky": _line_create_sticky,
    "update_sticky": _line_update_sticky,
    "delete_sticky": _line_delete_sticky,
    "sticky_to_work_item": _line_sticky_to_work_item,
    "create_quick_link": _line_create_quick_link,
    "update_quick_link": _line_update_quick_link,
    "delete_quick_link": _line_delete_quick_link,
    # projects
    "add_project_members": _line_add_project_members,
    "invite_project_members": _line_invite_project_members,
    "remove_project_members": _line_remove_project_members,
    "change_project_member_role": _line_change_project_member_role,
    "archive_project": _line_archive_project,
    "restore_project": _line_restore_project,
    "update_project": _line_update_project,
    "create_project": _line_create_project,
    # settings
    "create_label": _line_create_label,
    "update_label": _line_update_label,
    "delete_label": _line_delete_label,
    "create_state": _line_create_state,
    "update_state": _line_update_state,
    "delete_state": _line_delete_state,
    "create_estimate_point": _line_create_estimate_point,
    "update_estimate_point": _line_update_estimate_point,
    # templates
    "add_template_section": _line_add_template_section,
    "update_template_section": _line_update_template_section,
    "delete_template_section": _line_delete_template_section,
    "reorder_template_sections": _line_reorder_template_sections,
    "regenerate_template_section": _line_regenerate_template_section,
    "apply_template": _line_apply_template,
    "apply_template_to_many": _line_apply_template_to_many,
    "convert_to_template": _line_convert_to_template,
    "convert_to_template_to_many": _line_convert_to_template_to_many,
    "create_document_from_template": _line_create_document_from_template,
    "fill_empty_sections": _line_fill_empty_sections,
    "edit_template_card": _line_edit_template_card,
    "edit_template_row": _line_edit_template_row,
    "delete_template": _line_delete_template,
    # vault
    "vault_create_folder": _line_vault_create_folder,
    "vault_delete": _line_vault_delete,
    "vault_move": _line_vault_move,
    "vault_rename": _line_vault_rename,
    "vault_save_file": _line_vault_save_file,
    # views
    "create_view": _line_create_view,
    "update_view": _line_update_view,
    "delete_view": _line_delete_view,
    # visuals
    "insert_html_block": _line_insert_html_block,
    # webhooks
    "create_webhook": _line_create_webhook,
    "update_webhook": _line_update_webhook,
    "delete_webhook": _line_delete_webhook,
    "enable_webhook": _line_enable_webhook,
    "disable_webhook": _line_disable_webhook,
    # work items
    "create_work_item": _line_create_work_item,
    "create_work_items": _line_create_work_items,
    "create_work_items_from_table": _line_create_work_items_from_table,
    "update_work_item": _line_update_work_item,
    "update_work_items": _line_update_work_items,
    "archive_work_item": _line_archive_work_item,
    "archive_work_items": _line_archive_work_items,
    "delete_work_item": _line_delete_work_item,
    "delete_work_items": _line_delete_work_items,
    "restore_work_item": _line_restore_work_item,
    "add_work_item_attachment": _line_add_work_item_attachment,
    "add_work_item_link": _line_add_work_item_link,
    "add_work_item_reaction": _line_add_work_item_reaction,
    "remove_work_item_reaction": _line_remove_work_item_reaction,
    "add_work_item_relation": _line_add_work_item_relation,
    "remove_work_item_relation": _line_remove_work_item_relation,
    "add_work_item_subscribers": _line_add_work_item_subscribers,
    "remove_work_item_subscribers": _line_remove_work_item_subscribers,
}
