# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""webhooks Copilot tools."""

from plane.utils.copilot.base import Tool, registry
from plane.db.models import (
    Webhook,
    WebhookLog,
)
from plane.utils.copilot._helpers import (
    MAX_CONTEXT_ITEMS,
    _is_workspace_admin,
    _resolve_webhook,
    _resolve_workspace,
    _webhook_card,
)
from crum import set_current_user

def _run_list_webhooks(user, slug, args):

    if not _is_workspace_admin(user, slug):
        return {"error": "Workspace admins only"}
    webhooks = Webhook.objects.filter(workspace__slug=slug).order_by("-created_at")
    return {
        "webhooks": [
            {
                "id": str(w.id),
                "url": w.url,
                "is_active": w.is_active,
                "project": w.project,
                "issue": w.issue,
                "module": w.module,
                "cycle": w.cycle,
                "issue_comment": w.issue_comment,
            }
            for w in webhooks[:MAX_CONTEXT_ITEMS]
        ]
    }


def _run_list_webhook_deliveries(user, slug, args):

    if not _is_workspace_admin(user, slug):
        return {"error": "Workspace admins only"}
    webhook = _resolve_webhook(user, slug, args.get("webhook_id") or "")
    if webhook is None:
        return {"error": "Webhook not found or access denied"}
    logs = WebhookLog.objects.filter(workspace__slug=slug, webhook=webhook.id).order_by("-created_at")
    return {
        "deliveries": [
            {
                "id": str(log.id),
                "event_type": log.event_type,
                "request_method": log.request_method,
                "response_status": log.response_status,
                "retry_count": log.retry_count,
                "created_at": log.created_at.isoformat(),
            }
            for log in logs[:MAX_CONTEXT_ITEMS]
        ]
    }


def _execute_create_webhook(user, slug, args, project, project_id):
    from plane.app.serializers import WebhookSerializer

    if not _is_workspace_admin(user, slug):
        return {"error": "Workspace admins only"}
    workspace = _resolve_workspace(slug)
    if workspace is None:
        return {"error": "Workspace not found or access denied"}

    url = (args.get("url") or "").strip()
    if not url:
        return {"error": "A URL is required"}

    payload = {"url": url}
    for event in ("project", "issue", "module", "cycle", "issue_comment"):
        if args.get(event) is not None:
            payload[event] = bool(args[event])

    serializer = WebhookSerializer(data=payload, context={"request": None, "show_secret_key": False})
    if not serializer.is_valid():
        return {"error": "Invalid webhook", "details": serializer.errors}

    set_current_user(user)
    try:
        webhook = serializer.save(workspace_id=workspace.id)
    finally:
        set_current_user(None)

    # The secret is never returned to the model or written to the chat.
    return {
        "id": str(webhook.id),
        "url": webhook.url,
        "is_active": webhook.is_active,
        "project": webhook.project,
        "issue": webhook.issue,
        "module": webhook.module,
        "cycle": webhook.cycle,
        "issue_comment": webhook.issue_comment,
    }


def _execute_update_webhook(user, slug, args, project, project_id):
    from plane.app.serializers import WebhookSerializer

    if not _is_workspace_admin(user, slug):
        return {"error": "Workspace admins only"}
    webhook = _resolve_webhook(user, slug, args.get("webhook_id") or "")
    if webhook is None:
        return {"error": "Webhook not found or access denied"}

    updates = {}
    if args.get("url") is not None:
        updates["url"] = args["url"]
    for event in ("project", "issue", "module", "cycle", "issue_comment"):
        if args.get(event) is not None:
            updates[event] = bool(args[event])
    if not updates:
        return {"error": "Nothing to update"}

    serializer = WebhookSerializer(webhook, data=updates, partial=True, context={"request": None})
    if not serializer.is_valid():
        return {"error": "Invalid webhook", "details": serializer.errors}
    set_current_user(user)
    try:
        serializer.save()
    finally:
        set_current_user(None)
    return {
        "id": str(webhook.id),
        "url": webhook.url,
        "is_active": webhook.is_active,
        "project": webhook.project,
        "issue": webhook.issue,
        "module": webhook.module,
        "cycle": webhook.cycle,
        "issue_comment": webhook.issue_comment,
    }


def _execute_delete_webhook(user, slug, args, project, project_id):
    if not _is_workspace_admin(user, slug):
        return {"error": "Workspace admins only"}
    webhook = _resolve_webhook(user, slug, args.get("webhook_id") or "")
    if webhook is None:
        return {"error": "Webhook not found or access denied"}
    webhook_id, url = str(webhook.id), webhook.url
    set_current_user(user)
    try:
        webhook.delete()
    finally:
        set_current_user(None)
    return {"id": webhook_id, "url": url, "deleted": True}

# ------------------------------------------------------------------
# Vault writes (proposed, approved, then run here as the caller).
# ------------------------------------------------------------------


def _execute_enable_webhook(user, slug, args, project, project_id):
    if not _is_workspace_admin(user, slug):
        return {"error": "Workspace admins only"}
    webhook = _resolve_webhook(user, slug, args.get("webhook_id") or "")
    if webhook is None:
        return {"error": "Webhook not found or access denied"}
    set_current_user(user)
    try:
        webhook.is_active = True
        webhook.save(update_fields=["is_active", "updated_at"])
    finally:
        set_current_user(None)
    return {"id": str(webhook.id), "url": webhook.url, "is_active": True}


def _execute_disable_webhook(user, slug, args, project, project_id):
    if not _is_workspace_admin(user, slug):
        return {"error": "Workspace admins only"}
    webhook = _resolve_webhook(user, slug, args.get("webhook_id") or "")
    if webhook is None:
        return {"error": "Webhook not found or access denied"}
    set_current_user(user)
    try:
        webhook.is_active = False
        webhook.save(update_fields=["is_active", "updated_at"])
    finally:
        set_current_user(None)
    return {"id": str(webhook.id), "url": webhook.url, "is_active": False}


def _describe_list_webhooks(user, slug, args):
    return "Run list_webhooks"


def _describe_list_webhook_deliveries(user, slug, args):
    return "Run list_webhook_deliveries"


def _describe_create_webhook(user, slug, args):
    # The card must show the exact URL and the events before anything is
    # created: a webhook sends workspace data to an outside address.
    return _webhook_card(args)


def _describe_update_webhook(user, slug, args):
    return _webhook_card(args, prefix="Update webhook")


def _describe_delete_webhook(user, slug, args):
    webhook = _resolve_webhook(user, slug, args.get("webhook_id") or "")
    label = f"“{webhook.url}”" if webhook else args.get("webhook_id", "this webhook")
    return f"Delete webhook {label} permanently"
# Bulk archive/delete: one red card that names every matching item, the same
# way vault_delete names every file. The scope resolves server-side, so the
# card carries the concrete identifiers rather than the filter object.


def _describe_enable_webhook(user, slug, args):
    return f"Enable webhook {args.get('webhook_id', '')}"


def _describe_disable_webhook(user, slug, args):
    return f"Disable webhook {args.get('webhook_id', '')}"


def _activity_list_webhooks(args, index, total):
    return "Listing webhooks"


def _activity_list_webhook_deliveries(args, index, total):
    return "Reading webhook deliveries"


TOOLS = [
    Tool(
        name='list_webhooks',
        tier="read",
        area='webhooks',
        schema={
            "type": "function",
            "function": {
                "name": "list_webhooks",
                "description": "List the workspace's webhooks. Workspace admins only.",
                "parameters": {"type": "object", "properties": {}},
            },
            },
        run=_run_list_webhooks,
        describe=_describe_list_webhooks,
        activity_line=_activity_list_webhooks,
    ),
    Tool(
        name='list_webhook_deliveries',
        tier="read",
        area='webhooks',
        schema={
            "type": "function",
            "function": {
                "name": "list_webhook_deliveries",
                "description": "List a webhook's recent deliveries (logs). Workspace admins only.",
                "parameters": {
                    "type": "object",
                    "properties": {"webhook_id": {"type": "string"}},
                    "required": ["webhook_id"],
                },
            },
            },
        run=_run_list_webhook_deliveries,
        describe=_describe_list_webhook_deliveries,
        activity_line=_activity_list_webhook_deliveries,
    ),
    Tool(
        name='create_webhook',
        tier="destructive",
        area='webhooks',
        schema={
            "type": "function",
            "function": {
                "name": "create_webhook",
                "description": (
                    "Create a webhook that sends workspace data to an outside URL. Workspace admins "
                    "only. The approval card shows the exact URL and the events; the signing secret "
                    "is never shown. Requires a separate destructive approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "The HTTPS URL to deliver to"},
                        "project": {"type": "boolean", "description": "Send project events"},
                        "issue": {"type": "boolean", "description": "Send work item events"},
                        "module": {"type": "boolean", "description": "Send module events"},
                        "cycle": {"type": "boolean", "description": "Send cycle events"},
                        "issue_comment": {"type": "boolean", "description": "Send comment events"},
                    },
                    "required": ["url"],
                },
            },
            },
        execute=_execute_create_webhook,
        describe=_describe_create_webhook,
        workspace=True,
    ),
    Tool(
        name='update_webhook',
        tier="destructive",
        area='webhooks',
        schema={
            "type": "function",
            "function": {
                "name": "update_webhook",
                "description": (
                    "Change a webhook's URL or events. Workspace admins only. The approval card "
                    "shows the exact URL and the events; the signing secret is never shown. "
                    "Requires a separate destructive approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "webhook_id": {"type": "string"},
                        "url": {"type": "string"},
                        "project": {"type": "boolean"},
                        "issue": {"type": "boolean"},
                        "module": {"type": "boolean"},
                        "cycle": {"type": "boolean"},
                        "issue_comment": {"type": "boolean"},
                    },
                    "required": ["webhook_id"],
                },
            },
            },
        execute=_execute_update_webhook,
        describe=_describe_update_webhook,
        workspace=True,
    ),
    Tool(
        name='delete_webhook',
        tier="destructive",
        area='webhooks',
        schema={
            "type": "function",
            "function": {
                "name": "delete_webhook",
                "description": (
                    "Delete a webhook permanently. Workspace admins only. Requires a separate "
                    "destructive approval that names the URL."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {"webhook_id": {"type": "string"}},
                    "required": ["webhook_id"],
                },
            },
            },
        execute=_execute_delete_webhook,
        describe=_describe_delete_webhook,
        workspace=True,
    ),
    Tool(
        name='enable_webhook',
        tier="mutating",
        area='webhooks',
        schema={
            "type": "function",
            "function": {
                "name": "enable_webhook",
                "description": "Enable a disabled webhook. Workspace admins only. Requires approval.",
                "parameters": {
                    "type": "object",
                    "properties": {"webhook_id": {"type": "string"}},
                    "required": ["webhook_id"],
                },
            },
            },
        execute=_execute_enable_webhook,
        describe=_describe_enable_webhook,
        workspace=True,
    ),
    Tool(
        name='disable_webhook',
        tier="mutating",
        area='webhooks',
        schema={
            "type": "function",
            "function": {
                "name": "disable_webhook",
                "description": "Disable a webhook. Workspace admins only. Requires approval.",
                "parameters": {
                    "type": "object",
                    "properties": {"webhook_id": {"type": "string"}},
                    "required": ["webhook_id"],
                },
            },
            },
        execute=_execute_disable_webhook,
        describe=_describe_disable_webhook,
        workspace=True,
    ),
]

for _tool in TOOLS:
    registry.register(_tool)
