# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Copilot agent loop.

Two halves that never share trust:

* ``propose_turn`` — streams model output. Read tools run immediately; write
  tools are returned as *proposals* and never executed here.
* ``execute_action`` — runs a single approved proposal as the requesting user.

Every tool resolves against the acting user's own membership, so the copilot
inherits exactly the caller's permissions.
"""

from __future__ import annotations

import json
from typing import Generator, Optional

from django.db.models import Q
from openai import OpenAI

from plane.db.models import (
    Issue,
    Module,
    ModuleIssue,
    Project,
    ProjectMember,
    State,
)
from plane.utils.ai_provider import ResolvedAIProvider
from plane.utils.exception_logger import log_exception

MAX_TOOL_ROUNDS = 6
MAX_CONTEXT_ITEMS = 30

# Tools that only read. Everything else is proposed and approved.
READ_TOOLS = {"search_work_items", "get_work_item", "list_projects", "get_project_context", "search_pages"}

MUTATING_TOOLS = {
    "create_work_item",
    "update_work_item",
    "create_page",
    "add_work_items_to_module",
    "create_work_items_from_table",
}

# Single source of truth for which tools exist, shared with the workspace
# settings model so the UI cannot offer a switch for a tool that is not real.
ALL_TOOLS = READ_TOOLS | MUTATING_TOOLS

SYSTEM_PROMPT = """You are the copilot inside Plane, a project management app.

You help the user understand and change their workspace. You always ground your
answers in tool results: never invent work items, states, members, pages or
numbers.

Rules:
- Read freely. Any change you want to make must go through a tool call; the user
  is asked to approve each change before it happens, so describe clearly what
  the change will do.
- Prefer the smallest change that answers the request. Do not create work items
  the user did not ask for.
- Quote work item identifiers exactly as returned by tools.
- Be concise. Use short paragraphs and bullet lists. Refer to work items as
  "IDENTIFIER title" when you mention them.
"""


def _tool_schemas() -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": "search_work_items",
                "description": "Search work items in a project by text, or list recent ones.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string", "description": "Project id (UUID) or identifier, e.g. OWNIT"},
                        "query": {"type": "string", "description": "Optional text to match against titles"},
                    },
                    "required": ["project_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_work_item",
                "description": "Fetch one work item by its UUID or identifier (e.g. ENG-12).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "identifier": {"type": "string", "description": "UUID or human identifier"},
                    },
                    "required": ["project_id", "identifier"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "list_projects",
                "description": "List the projects in this workspace the user can access.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_project_context",
                "description": "Get a project's states, members, modules and work item counts.",
                "parameters": {
                    "type": "object",
                    "properties": {"project_id": {"type": "string"}},
                    "required": ["project_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "search_pages",
                "description": "Search a project's pages by title, or list recent ones.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "query": {"type": "string", "description": "Optional text to match against page names"},
                    },
                    "required": ["project_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "create_work_item",
                "description": "Propose creating a work item. Requires user approval.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "name": {"type": "string"},
                        "description_html": {"type": "string", "description": "Optional HTML body"},
                        "priority": {"type": "string", "enum": ["urgent", "high", "medium", "low", "none"]},
                        "state_id": {
                            "type": "string",
                            "description": (
                                "Optional state UUID — only from get_project_context; omit to "
                                "use the project's default state"
                            ),
                        },
                        "module_id": {"type": "string", "description": "Optional module UUID to file it under"},
                    },
                    "required": ["project_id", "name"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "update_work_item",
                "description": "Propose changing a work item's name, description, priority or state. "
                "Requires approval.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "identifier": {"type": "string"},
                        "name": {"type": "string"},
                        "description_html": {"type": "string"},
                        "priority": {"type": "string", "enum": ["urgent", "high", "medium", "low", "none"]},
                        "state_id": {"type": "string"},
                    },
                    "required": ["project_id", "identifier"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "create_page",
                "description": "Propose creating a Page in a project. Requires approval.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "name": {"type": "string"},
                        "description_html": {"type": "string"},
                    },
                    "required": ["project_id", "name"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "add_work_items_to_module",
                "description": "Propose adding existing work items to a module. Requires approval.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "module_id": {"type": "string"},
                        "identifiers": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["project_id", "module_id", "identifiers"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "create_work_items_from_table",
                "description": (
                    "Create one sub-item per row of a tasks table in a work item's description, "
                    "linked back to its row, with dependencies as relations. Safe to run again: "
                    "rows that already have an item are skipped. Use it when the user asks to "
                    "create the work items from the plan or its tasks table."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "identifier": {
                            "type": "string",
                            "description": "The work item that holds the tasks table, e.g. TENANCY-4",
                        },
                        "block_id": {
                            "type": "string",
                            "description": "Optional: a specific tasks table's block id",
                        },
                    },
                    "required": ["project_id", "identifier"],
                },
            },
        },
    ]


def _accessible_projects(user, slug: str):
    """Projects in the workspace the user is actually an active member of."""
    project_ids = ProjectMember.objects.filter(
        member=user,
        workspace__slug=slug,
        is_active=True,
    ).values_list("project_id", flat=True)
    return Project.objects.filter(workspace__slug=slug, pk__in=project_ids)


def _resolve_project(user, slug: str, project_ref: str) -> Optional[Project]:
    """Resolve a project the user can access, by UUID or identifier.

    Models frequently pass the project's identifier (``OWNIT``) rather than its
    UUID. ``filter(pk=<non-uuid>)`` raises ``ValidationError`` on a UUIDField,
    so resolve defensively and return None when nothing matches.
    """
    if not project_ref:
        return None
    projects = _accessible_projects(user, slug)
    try:
        project = projects.filter(pk=project_ref).first()
    except Exception:
        project = None
    if project is None:
        project = projects.filter(identifier__iexact=str(project_ref)).first()
    return project


def _issue_identifier(issue: Issue) -> str:
    """The human work-item identifier, e.g. ``OWNIT-12``.

    There is no ``identifier`` column on Issue in this fork: the identifier is
    ``project.identifier`` + ``-`` + ``sequence_id``.
    """
    return f"{issue.project.identifier}-{issue.sequence_id}"


def _resolve_issue(user, slug: str, project_ref: str, identifier: str) -> Optional[Issue]:
    """Resolve an issue by UUID ("7dad219a-…"), by identifier ("OWNIT-12"), or by
    bare sequence ("12", scoped to the project)."""
    project = _resolve_project(user, slug, project_ref)
    if project is None:
        return None
    queryset = Issue.issue_objects.filter(project_id=project.id, workspace__slug=slug)

    ref = str(identifier or "").strip()
    if not ref:
        return None

    # 1. UUID.
    try:
        issue = queryset.filter(pk=ref).first()
        if issue is not None:
            return issue
    except Exception:
        pass

    # 2. "PROJ-123" -> strip the project-identifier prefix, keep the sequence.
    prefix = project.identifier
    if prefix and ref.upper().startswith(f"{prefix.upper()}-"):
        ref = ref[len(prefix) + 1 :]

    # 3. Bare sequence.
    try:
        sequence = int(ref)
    except (ValueError, TypeError):
        return None
    return queryset.filter(sequence_id=sequence).first()


def run_read_tool(user, slug: str, name: str, args: dict) -> dict:
    """Execute a read-only tool. Returns a JSON-serializable payload."""
    if name == "list_projects":
        projects = _accessible_projects(user, slug)
        return {
            "projects": [
                {"id": str(project.id), "name": project.name, "identifier": project.identifier}
                for project in projects[:50]
            ]
        }

    if name == "search_work_items":
        project = _resolve_project(user, slug, args.get("project_id"))
        if project is None:
            return {"error": "Project not found or access denied"}
        queryset = Issue.issue_objects.select_related("project", "state").filter(
            project_id=project.id, workspace__slug=slug
        )
        query = (args.get("query") or "").strip()
        if query:
            queryset = queryset.filter(name__icontains=query)
        items = queryset.order_by("-updated_at")[:MAX_CONTEXT_ITEMS]
        return {
            "work_items": [
                {
                    "id": str(issue.id),
                    "identifier": _issue_identifier(issue),
                    "name": issue.name,
                    "priority": issue.priority,
                    "state": issue.state.name if issue.state else None,
                }
                for issue in items
            ]
        }

    if name == "get_work_item":
        issue = _resolve_issue(user, slug, args.get("project_id"), args.get("identifier", ""))
        if issue is None:
            return {"error": "Work item not found or access denied"}
        return {
            "id": str(issue.id),
            "identifier": _issue_identifier(issue),
            "name": issue.name,
            "description_text": issue.description_stripped or "",
            "priority": issue.priority,
            "state": issue.state.name if issue.state else None,
            "assignees": [member.assignee.email for member in issue.assignees.all()],
        }

    if name == "get_project_context":
        project = _resolve_project(user, slug, args.get("project_id"))
        if project is None:
            return {"error": "Project not found or access denied"}
        states = State.objects.filter(project_id=project.id).values("id", "name", "group")
        modules = Module.objects.filter(project_id=project.id, archived_at__isnull=True).values(
            "id", "name"
        )[:30]
        return {
            "project": {"id": str(project.id), "name": project.name, "identifier": project.identifier},
            "states": [{"id": str(state["id"]), "name": state["name"], "group": state["group"]} for state in states],
            "modules": [{"id": str(module["id"]), "name": module["name"]} for module in modules],
        }

    if name == "search_pages":
        from plane.db.models import Page, ProjectPage

        project = _resolve_project(user, slug, args.get("project_id"))
        if project is None:
            return {"error": "Project not found or access denied"}

        # Only pages shared into this project, and never someone else's
        # private page.
        page_ids = ProjectPage.objects.filter(
            project_id=project.id, deleted_at__isnull=True
        ).values_list("page_id", flat=True)
        # Same visibility rule as the pages API: your own pages, plus any page
        # someone made public. A private page owned by another member is not
        # visible to the copilot either.
        queryset = Page.objects.filter(
            workspace__slug=slug,
            pk__in=page_ids,
            archived_at__isnull=True,
        ).filter(Q(owned_by=user) | Q(access=Page.PUBLIC_ACCESS))

        query = (args.get("query") or "").strip()
        if query:
            queryset = queryset.filter(name__icontains=query)

        pages = queryset.order_by("-updated_at")[:MAX_CONTEXT_ITEMS]
        return {
            "pages": [
                {"id": str(page.id), "name": page.name, "updated_at": page.updated_at.isoformat()} for page in pages
            ]
        }

    return {"error": f"Unknown tool: {name}"}


def describe_action(user, slug: str, name: str, args: dict) -> str:
    """Human-readable one-liner shown on the approval card."""
    if name == "create_work_item":
        return f"Create work item “{args.get('name', '')}”"
    if name == "update_work_item":
        fields = [field for field in ("name", "description_html", "priority", "state_id") if args.get(field)]
        return f"Update {args.get('identifier', 'work item')} ({', '.join(fields) or 'no fields'})"
    if name == "create_page":
        return f"Create page “{args.get('name', '')}”"
    if name == "add_work_items_to_module":
        count = len(args.get("identifiers") or [])
        return f"Add {count} work item(s) to module"
    if name == "create_work_items_from_table":
        return f"Create work items from the tasks table in {args.get('identifier', 'this work item')}"
    return f"Run {name}"


def disabled_tools_for(workspace) -> set[str]:
    """Tools switched off for this workspace.

    A disabled tool is removed from the schema entirely rather than rejected
    after the model calls it: a tool the model cannot see is one it will not
    try to use, which avoids the "I am not allowed to do that" dead end.
    """
    if workspace is None:
        return set()
    settings = getattr(workspace, "ai_settings", None) or {}
    disabled = settings.get("disabled_tools") or []
    if not isinstance(disabled, list):
        return set()
    # Ignore unknown keys so a stale setting cannot break a turn.
    return {tool for tool in disabled if tool in ALL_TOOLS}


def tool_schemas(disabled: set[str] | None = None) -> list[dict]:
    """The tool definitions offered to the model, minus anything disabled."""
    disabled = disabled or set()
    return [schema for schema in _tool_schemas() if schema["function"]["name"] not in disabled]


def propose_turn(
    provider: ResolvedAIProvider,
    user,
    slug: str,
    messages: list[dict],
    context: Optional[dict] = None,
    disabled_tools: Optional[set[str]] = None,
) -> Generator[dict, None, None]:
    """Stream one assistant turn.

    Yields event dicts: ``text_delta``, ``tool_call_proposed``, ``tool_result``,
    ``error``, ``done``.
    """
    client = OpenAI(api_key=provider.api_key, base_url=provider.base_url, timeout=180)

    disabled_tools = disabled_tools or set()
    system = SYSTEM_PROMPT
    if disabled_tools:
        # Tell the model plainly, so it can explain itself instead of
        # hallucinating an action or silently doing nothing.
        system += (
            "\n\nSome actions are switched off in this workspace: "
            + ", ".join(sorted(disabled_tools))
            + ". If a request needs one, say plainly that it is disabled in workspace settings."
        )
    if context:
        project = context.get("project") if isinstance(context, dict) else None
        if isinstance(project, dict):
            name = project.get("name") or "this project"
            identifier = project.get("identifier") or ""
            project_id = project.get("id") or ""
            system += (
                f'\n\nThe user is currently inside the project "{name}"'
                + (f" (identifier {identifier}" if identifier else "")
                + (f", id {project_id}).\n" if project_id else ".\n")
                + 'When they refer to "this project", "my items", "our work items", "the pages" or similar, '
                "assume they mean this project unless they say otherwise. Prefer its own "
                f"{'identifier' if identifier else 'id'} when calling a tool.\n"
            )
        else:
            system += f"\n\nContext supplied by the app:\n{json.dumps(context, default=str)[:4000]}"

    conversation: list[dict] = [{"role": "system", "content": system}, *messages]
    proposed: list[dict] = []

    for _ in range(MAX_TOOL_ROUNDS):
        try:
            stream = client.chat.completions.create(
                model=provider.model,
                messages=conversation,
                tools=tool_schemas(disabled_tools),
                stream=True,
            )
        except Exception as e:
            log_exception(e)
            yield {"type": "error", "message": f"Provider error: {e.__class__.__name__}"}
            return

        assistant_text: list[str] = []
        # Tool call fragments arrive split across chunks; accumulate by index.
        tool_calls: dict[int, dict] = {}

        try:
            for chunk in stream:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if delta.content:
                    assistant_text.append(delta.content)
                    yield {"type": "text_delta", "text": delta.content}
                for call in delta.tool_calls or []:
                    slot = tool_calls.setdefault(
                        call.index,
                        {"id": "", "name": "", "arguments": ""},
                    )
                    if call.id:
                        slot["id"] = call.id
                    if call.function and call.function.name:
                        slot["name"] += call.function.name
                    if call.function and call.function.arguments:
                        slot["arguments"] += call.function.arguments
        except Exception as e:
            log_exception(e)
            yield {"type": "error", "message": f"Stream interrupted: {e.__class__.__name__}"}
            return

        if not tool_calls:
            break

        # Some providers (Ollama and several local servers) do not stream a
        # tool-call id, and others mistake the first chunk for the whole call.
        # Without an id the follow-up tool message is rejected, so synthesise a
        # stable one when the stream did not supply it.
        for index, slot in tool_calls.items():
            if not slot["id"]:
                slot["id"] = f"call_{index}"

        conversation.append(
            {
                "role": "assistant",
                "content": "".join(assistant_text) or None,
                "tool_calls": [
                    {
                        "id": call["id"],
                        "type": "function",
                        "function": {"name": call["name"], "arguments": call["arguments"]},
                    }
                    for call in tool_calls.values()
                ],
            }
        )

        for call in tool_calls.values():
            try:
                args = json.loads(call["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {}

            if call["name"] in READ_TOOLS:
                # A failing tool must not kill the whole turn: surface the
                # error as a tool result so the model can explain or retry,
                # rather than leaking a bare exception to the client.
                try:
                    result = run_read_tool(user, slug, call["name"], args)
                except Exception as e:
                    log_exception(e)
                    result = {"error": f"Tool {call['name']} failed: {e.__class__.__name__}"}
                yield {"type": "tool_result", "tool": call["name"], "result": result}
                conversation.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": json.dumps(result, default=str)[:12000],
                    }
                )
            elif call["name"] in MUTATING_TOOLS:
                action = {
                    "id": call["id"],
                    "tool": call["name"],
                    "arguments": args,
                    "description": describe_action(user, slug, call["name"], args),
                }
                proposed.append(action)
                yield {"type": "tool_call_proposed", "action": action}
                conversation.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": "Proposed to the user for approval.",
                    }
                )
            else:
                conversation.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": "Unknown tool.",
                    }
                )

        if proposed:
            # Stop after proposing: the user decides before anything mutates.
            break

    yield {"type": "done", "proposed": proposed}


def execute_action(user, slug: str, tool: str, args: dict) -> dict:
    """Execute one approved action.

    Writes go through the model layer under ``crum``'s current-user hook so
    authorship, activity logging and HTML sanitization behave exactly as they
    do for a request from the UI. Permission is re-checked here against the
    approving user, not the user who saw the proposal.
    """
    from crum import set_current_user

    from plane.app.serializers import IssueCreateSerializer
    from plane.db.models import Page, ProjectPage

    project = _resolve_project(user, slug, args.get("project_id"))
    if project is None:
        return {"error": "Project not found or access denied"}
    # From here on, use the resolved UUID — never whatever string the model
    # passed (it may have handed us the identifier, e.g. "OWNIT").
    project_id = str(project.id)

    if tool == "create_work_item":
        payload = {
            "name": args.get("name"),
            "description_html": args.get("description_html") or "<p></p>",
            "priority": args.get("priority") or "none",
            "assignee_ids": [],
            "label_ids": [],
        }
        # The model often fills optional fields with a plausible-looking but
        # invented state id. Only accept it when it is a real state of this
        # project; otherwise leave it out and let Issue.save() pick the
        # project's default state.
        state_id = args.get("state_id")
        if state_id and State.objects.filter(pk=state_id, project_id=project_id).exists():
            payload["state_id"] = state_id

        serializer = IssueCreateSerializer(
            data=payload,
            context={
                "project_id": project_id,
                "workspace_id": str(project.workspace_id),
                "default_assignee_id": str(project.default_assignee_id) if project.default_assignee_id else None,
            },
        )
        if not serializer.is_valid():
            return {"error": "Invalid work item", "details": serializer.errors}

        set_current_user(user)
        try:
            issue = serializer.save()
        finally:
            set_current_user(None)

        module_id = args.get("module_id")
        if module_id:
            module = Module.objects.filter(pk=module_id, project_id=project_id).first()
            if module is None:
                # The work item exists; report the partial failure instead of
                # rolling back behind the user's back.
                return {
                    "id": str(issue.id),
                    "identifier": _issue_identifier(issue),
                    "warning": "Work item created, but the module was not found",
                }
            ModuleIssue.objects.get_or_create(
                module=module,
                issue=issue,
                project_id=project_id,
                workspace_id=project.workspace_id,
            )

        return {"id": str(issue.id), "identifier": _issue_identifier(issue)}

    if tool == "update_work_item":
        issue = _resolve_issue(user, slug, project_id, args.get("identifier", ""))
        if issue is None:
            return {"error": "Work item not found or access denied"}

        updates = {}
        if args.get("name"):
            updates["name"] = args["name"]
        if args.get("description_html"):
            # Route through the API validator: it sanitizes HTML and rejects
            # oversized payloads exactly as the UI path does.
            from plane.utils.content_validator import validate_html_content

            is_valid, message, clean_html = validate_html_content(args["description_html"])
            if not is_valid:
                return {"error": f"Description rejected: {message}"}
            updates["description_html"] = clean_html or args["description_html"]
        if args.get("priority"):
            updates["priority"] = args["priority"]
        if args.get("state_id"):
            if not State.objects.filter(pk=args["state_id"], project_id=project_id).exists():
                return {"error": "State not found in this project"}
            updates["state_id"] = args["state_id"]

        if not updates:
            return {"error": "Nothing to update"}

        set_current_user(user)
        try:
            for field, value in updates.items():
                setattr(issue, field, value)
            issue.save()
        finally:
            set_current_user(None)
        return {"id": str(issue.id), "identifier": _issue_identifier(issue), "updated": list(updates)}

    if tool == "create_page":
        from plane.utils.content_validator import validate_html_content

        html = args.get("description_html") or "<p></p>"
        is_valid, message, clean_html = validate_html_content(html)
        if not is_valid:
            return {"error": f"Page body rejected: {message}"}

        set_current_user(user)
        try:
            page = Page.objects.create(
                workspace=project.workspace,
                name=args.get("name") or "Untitled",
                description_html=clean_html or html,
                owned_by=user,
            )
            ProjectPage.objects.create(
                project_id=project_id,
                page=page,
                workspace=project.workspace,
                created_by=user,
                updated_by=user,
            )
        finally:
            set_current_user(None)
        return {"id": str(page.id), "name": page.name}

    if tool == "add_work_items_to_module":
        module = Module.objects.filter(pk=args.get("module_id"), project_id=project_id).first()
        if module is None:
            return {"error": "Module not found in this project"}

        added, missing = 0, []
        for identifier in args.get("identifiers") or []:
            issue = _resolve_issue(user, slug, project_id, identifier)
            if issue is None:
                missing.append(identifier)
                continue
            ModuleIssue.objects.get_or_create(
                module=module,
                issue=issue,
                project_id=project_id,
                workspace_id=project.workspace_id,
            )
            added += 1
        return {"added": added, "missing": missing}

    if tool == "create_work_items_from_table":
        from plane.utils.copilot_tasks_table import create_from_tasks_table

        parent = _resolve_issue(user, slug, project_id, args.get("identifier"))
        if parent is None:
            return {"error": "Work item not found or access denied"}
        from crum import set_current_user

        set_current_user(user)
        try:
            return create_from_tasks_table(user, slug, project, parent, args.get("block_id") or "")
        finally:
            set_current_user(None)

    return {"error": f"Unsupported action: {tool}"}
