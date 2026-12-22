# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Personal memory Copilot tools.

The copilot proposes a ``remember`` when it learns something durable about the
user (a preference, a convention, a decision) and a ``forget`` when the user
asks it to drop one of those. Both are write-tier proposals shown on a light
approval card; the memory never changes shared workspace data, so it sits
outside the undo system. Memory is scoped to (user, workspace) and rendered
back to the model as fenced data on later turns.
"""

from crum import set_current_user

from plane.db.models import CopilotUserMemory
from plane.utils.copilot._helpers import _is_workspace_member, _resolve_workspace
from plane.utils.copilot.base import Tool, registry


def _execute_remember(user, slug, args, project, project_id):
    workspace = _resolve_workspace(slug)
    if workspace is None or not _is_workspace_member(user, slug):
        return {"error": "Workspace not found or access denied"}

    text = (args.get("text") or "").strip()
    if not text:
        return {"error": "Nothing to remember"}
    text = text[:4000]
    source = (args.get("source") or "").strip()[:512]

    set_current_user(user)
    try:
        memory = CopilotUserMemory.objects.create(user=user, workspace=workspace, text=text, source_message=source)
    finally:
        set_current_user(None)
    return {"id": str(memory.id), "text": memory.text}


def _execute_forget(user, slug, args, project, project_id):
    workspace = _resolve_workspace(slug)
    if workspace is None or not _is_workspace_member(user, slug):
        return {"error": "Workspace not found or access denied"}

    queryset = CopilotUserMemory.objects.filter(user=user, workspace=workspace)
    memory_id = args.get("memory_id")
    if memory_id:
        matches = list(queryset.filter(pk=memory_id))
    else:
        text = (args.get("text") or "").strip()
        if not text:
            return {"error": "Pass memory_id or the text to forget"}
        matches = list(queryset.filter(text__icontains=text))

    if not matches:
        return {"error": "No matching memory to forget"}

    removed = []
    set_current_user(user)
    try:
        for memory in matches:
            removed.append({"id": str(memory.id), "text": memory.text})
            memory.delete()
    finally:
        set_current_user(None)
    return {"forgotten": removed, "count": len(removed)}


def _describe_remember(user, slug, args):
    text = (args.get("text") or "").strip()
    return f"Remember “{text[:60]}” about you"


def _describe_forget(user, slug, args):
    if args.get("memory_id"):
        return f"Forget the memory {args.get('memory_id')}"
    return f"Forget the memory “{(args.get('text') or '').strip()[:60]}”"


TOOLS = [
    Tool(
        name="remember",
        tier="mutating",
        area="memory",
        schema={
            "type": "function",
            "function": {
                "name": "remember",
                "description": (
                    "Propose saving a single durable fact about the user to their personal copilot memory, "
                    "so it is remembered across conversations — a preference, a convention, a decision or "
                    "how they like things done. Keep it one concrete, self-contained sentence. Pass a short "
                    "`source` note describing where you learned it. Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "The one-sentence memory to save"},
                        "source": {"type": "string", "description": "Where this came from, briefly"},
                    },
                    "required": ["text"],
                },
            },
        },
        execute=_execute_remember,
        describe=_describe_remember,
        workspace=True,
    ),
    Tool(
        name="forget",
        tier="mutating",
        area="memory",
        schema={
            "type": "function",
            "function": {
                "name": "forget",
                "description": (
                    "Propose removing one of the user's saved personal memories. Pass either `memory_id` "
                    "(the exact memory) or `text` (a phrase matching what to forget). Requires approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "memory_id": {"type": "string", "description": "The memory's id to remove"},
                        "text": {"type": "string", "description": "A phrase matching the memory to forget"},
                    },
                    "required": [],
                },
            },
        },
        execute=_execute_forget,
        describe=_describe_forget,
        workspace=True,
    ),
]

for _tool in TOOLS:
    registry.register(_tool)
