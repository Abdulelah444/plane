# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from asgiref.sync import async_to_sync
from django.db import IntegrityError, transaction
from django.http import HttpResponse
from django.db.models import Count, Q
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response

from plane.app.permissions import ROLE, allow_permission
from plane.app.serializers import (
    CopilotUserMemorySerializer,
    ProjectAISettingsSerializer,
    UserAIProviderSerializer,
    UserCopilotSettingsSerializer,
)
from plane.db.models import (
    CopilotFeedback,
    CopilotMessage,
    CopilotProposal,
    CopilotSession,
    EmbeddingModel,
    Project,
    UserAIProvider,
    UserCopilotSettings,
    Workspace,
    WorkspaceMember,
)
from plane.license.utils.encryption import decrypt_data
from plane.utils.ai_copilot import describe_action, proposal_card_status
from plane.utils.ai_provider_check import discover_models, test_provider
from plane.utils import copilot_embedding
from plane.utils.copilot.visual_fences import visual_fences
from plane.utils.copilot_surfaces import surface_payload
from plane.utils.copilot_transcript import format_session_transcript
from plane.utils.copilot_usage import USER_TOKEN_BUDGET_KEY, WORKSPACE_TOKEN_BUDGET_KEY

from .base import BaseAPIView


def _parse_budgets(data) -> tuple[object, object, str | None]:
    """Validate the two optional daily token budgets in a settings payload.

    Returns ``(token_budget, user_token_budget)`` where each is ``None`` for
    blank/unlimited; a third element is a non-empty error string when either
    value is invalid (zero, negative, or not a whole number).
    """
    values = {}
    for key in (WORKSPACE_TOKEN_BUDGET_KEY, USER_TOKEN_BUDGET_KEY):
        raw = data.get(key) if isinstance(data, dict) else None
        if raw in (None, ""):
            values[key] = None
            continue
        if isinstance(raw, bool):
            return None, None, f"{key} must be a whole number of tokens"
        try:
            number = int(raw)
        except (TypeError, ValueError):
            return None, None, f"{key} must be a whole number of tokens"
        if number < 1:
            return None, None, f"{key} must be at least 1 token"
        values[key] = number
    return values[WORKSPACE_TOKEN_BUDGET_KEY], values[USER_TOKEN_BUDGET_KEY], None


class UserAIProviderEndpoint(BaseAPIView):
    """Per-user AI provider configuration.

    Every route is scoped to the requesting user: a user can only see and
    change their own providers.
    """

    def get_queryset(self):
        return UserAIProvider.objects.filter(user=self.request.user)

    def get(self, request, provider_id=None):
        if provider_id:
            provider = self.get_queryset().filter(pk=provider_id).first()
            if not provider:
                return Response({"error": "Provider not found"}, status=status.HTTP_404_NOT_FOUND)
            # Reachability is deliberately not probed here: a detail fetch
            # should be instant. The settings screen calls /models/ and /test/
            # explicitly, which is where a slow endpoint is expected.
            serializer = UserAIProviderSerializer(provider, context={"request": request})
            return Response(serializer.data, status=status.HTTP_200_OK)

        serializer = UserAIProviderSerializer(self.get_queryset(), many=True, context={"request": request})
        return Response(serializer.data, status=status.HTTP_200_OK)

    def post(self, request):
        serializer = UserAIProviderSerializer(data=request.data, context={"request": request})
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    def patch(self, request, provider_id):
        provider = self.get_queryset().filter(pk=provider_id).first()
        if not provider:
            return Response({"error": "Provider not found"}, status=status.HTTP_404_NOT_FOUND)

        serializer = UserAIProviderSerializer(provider, data=request.data, partial=True, context={"request": request})
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data, status=status.HTTP_200_OK)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    def delete(self, request, provider_id):
        provider = self.get_queryset().filter(pk=provider_id).first()
        if not provider:
            return Response({"error": "Provider not found"}, status=status.HTTP_404_NOT_FOUND)

        provider.deleted_at = timezone.now()
        provider.is_default = False
        provider.save(update_fields=["deleted_at", "is_default", "updated_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class ProjectAISettingsEndpoint(BaseAPIView):
    """Read and write a project's copilot settings (section templates)."""

    def get_project(self, slug, project_id):
        return Project.objects.filter(pk=project_id, workspace__slug=slug).first()

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def get(self, request, slug, project_id):
        project = self.get_project(slug, project_id)
        if not project:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)
        return Response(project.ai_settings or {"sections": []}, status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def patch(self, request, slug, project_id):
        project = self.get_project(slug, project_id)
        if not project:
            return Response({"error": "Project not found"}, status=status.HTTP_404_NOT_FOUND)

        # Full replacement, not a merge: the settings form always sends the
        # whole list, and a merge would make removing a section impossible.
        serializer = ProjectAISettingsSerializer(data={**request.data, "sections": request.data.get("sections", [])})
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        project.ai_settings = serializer.validated_data
        project.save(update_fields=["ai_settings", "updated_at"])
        return Response(project.ai_settings, status=status.HTTP_200_OK)


class UserAIStatusEndpoint(BaseAPIView):
    """Whether the requesting user can use AI features right now.

    This exists because ``/api/instances/`` is cached server-wide (and is not
    user-specific), so it can only report the instance key. A user with their
    own provider must still see the AI affordances.
    """

    def get(self, request):
        from plane.utils.ai_provider import has_any_provider, has_personal_provider

        # The active provider's effective context window (tokens), so the
        # composer can show how much of the model's budget a long message uses.
        context_window = None
        try:
            from plane.utils.ai_provider import require_personal_provider
            from plane.utils.copilot_context import context_window_for

            context_window = context_window_for(require_personal_provider(request.user, task="chat"))
        except Exception:  # noqa: BLE001 - no provider means no budget to show
            context_window = None

        return Response(
            {
                "is_ai_configured": has_any_provider(request.user),
                # The copilot refuses the instance key, so it preflights on this
                # instead: true only when the user has a personal provider.
                "is_personal_provider_configured": has_personal_provider(request.user),
                "provider_count": UserAIProvider.objects.filter(user=request.user).count(),
                "context_window": context_window,
            },
            status=status.HTTP_200_OK,
        )


class UserCopilotSettingsEndpoint(BaseAPIView):
    """Read and write the requesting user's Copilot window-mode preference.

    Per person, not per workspace: the mode and dock side follow the user
    between devices. A missing row means "never set" and defaults to docked on
    the right, without creating one until the user actually changes it.
    """

    def get(self, request):
        settings_row = UserCopilotSettings.objects.filter(user=request.user).first()
        if settings_row is None:
            payload = {
                "mode": UserCopilotSettings.MODE_DOCKED,
                "dock_side": UserCopilotSettings.SIDE_RIGHT,
                "always_show_diffs": True,
                "memory_enabled": True,
                "inline_edits_enabled": True,
                "selection_suggestions_enabled": True,
                "reasoning_display": UserCopilotSettings.REASONING_COLLAPSED,
                # One flat switch per inline surface, all ON for a new user.
                **surface_payload(None),
            }
        else:
            payload = {
                "mode": settings_row.mode,
                "dock_side": settings_row.dock_side,
                "always_show_diffs": settings_row.always_show_diffs,
                "memory_enabled": settings_row.memory_enabled,
                "inline_edits_enabled": settings_row.inline_edits_enabled,
                "selection_suggestions_enabled": settings_row.selection_suggestions_enabled,
                "reasoning_display": settings_row.reasoning_display,
                **surface_payload(settings_row),
            }
        return Response(payload, status=status.HTTP_200_OK)

    def patch(self, request):
        settings_row, _ = UserCopilotSettings.objects.get_or_create(user=request.user)
        serializer = UserCopilotSettingsSerializer(settings_row, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response(
                {
                    "mode": settings_row.mode,
                    "dock_side": settings_row.dock_side,
                    "always_show_diffs": settings_row.always_show_diffs,
                    "memory_enabled": settings_row.memory_enabled,
                    "inline_edits_enabled": settings_row.inline_edits_enabled,
                    "selection_suggestions_enabled": settings_row.selection_suggestions_enabled,
                    "reasoning_display": settings_row.reasoning_display,
                    **surface_payload(settings_row),
                },
                status=status.HTTP_200_OK,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class CopilotUserMemoryEndpoint(BaseAPIView):
    """The requesting user's personal copilot memories.

    Scoped to (user, workspace): a user can only see and change their own
    memories in the URL's workspace. List/create live on the collection route,
    edit/delete on the detail route, and ``clear/`` removes every entry (the
    "clear all" affordance); turning memory off is a ``UserCopilotSettings``
    field, not a delete.
    """

    def _scope(self, slug):
        from plane.db.models import CopilotUserMemory

        return CopilotUserMemory.objects.filter(user=self.request.user, workspace__slug=slug)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def get(self, request, slug):
        workspace = Workspace.objects.filter(slug=slug).first()
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)
        entries = list(self._scope(slug))
        serializer = CopilotUserMemorySerializer(entries, many=True)
        return Response(
            {"memories": serializer.data, "memory_enabled": _memory_enabled_for(request.user)},
            status=status.HTTP_200_OK,
        )

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug):
        workspace = Workspace.objects.filter(slug=slug).first()
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)
        serializer = CopilotUserMemorySerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        from plane.db.models import CopilotUserMemory

        memory = CopilotUserMemory.objects.create(
            user=request.user,
            workspace=workspace,
            text=serializer.validated_data["text"],
            source_message=(serializer.validated_data.get("source_message") or "")[:512],
        )
        return Response(CopilotUserMemorySerializer(memory).data, status=status.HTTP_201_CREATED)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def patch(self, request, slug, memory_id):
        memory = self._scope(slug).filter(pk=memory_id).first()
        if memory is None:
            return Response({"error": "Memory not found"}, status=status.HTTP_404_NOT_FOUND)
        serializer = CopilotUserMemorySerializer(memory, data=request.data, partial=True)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        serializer.save()
        return Response(CopilotUserMemorySerializer(memory).data, status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def delete(self, request, slug, memory_id):
        memory = self._scope(slug).filter(pk=memory_id).first()
        if memory is None:
            return Response({"error": "Memory not found"}, status=status.HTTP_404_NOT_FOUND)
        memory.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


def _memory_enabled_for(user) -> bool:
    """Whether the user's personal memory is on (never set means on)."""
    row = UserCopilotSettings.objects.filter(user=user).first()
    return row.memory_enabled if row is not None else True


class CopilotUserMemoryClearEndpoint(BaseAPIView):
    """Delete all of the requesting user's memories in a workspace."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def delete(self, request, slug):
        from plane.db.models import CopilotUserMemory

        CopilotUserMemory.objects.filter(user=request.user, workspace__slug=slug).delete()
        return Response({"cleared": True}, status=status.HTTP_200_OK)


def _resolve_credentials(request):
    """Credentials for discovery/testing.

    A saved provider is probed with its stored key, so the UI never has to send
    a secret back. An unsaved one (setting up a new provider) uses the key in
    the request body.
    """
    provider_id = request.data.get("provider_id")
    if provider_id:
        provider = UserAIProvider.objects.filter(user=request.user, pk=provider_id).first()
        if provider is None:
            return None, None, None, Response({"error": "Provider not found"}, status=status.HTTP_404_NOT_FOUND)
        base_url = request.data.get("base_url") or provider.base_url
        model = request.data.get("model") or provider.model
        api_key = decrypt_data(provider.api_key_encrypted) if provider.api_key_encrypted else ""
        return base_url, model, api_key, None

    base_url = request.data.get("base_url") or ""
    model = request.data.get("model") or ""
    api_key = request.data.get("api_key") or ""
    if not base_url:
        return None, None, None, Response({"error": "A base URL is required"}, status=status.HTTP_400_BAD_REQUEST)
    return base_url, model, api_key, None


class UserAIProviderModelsEndpoint(BaseAPIView):
    """Discover the models an endpoint offers, for the settings dropdown."""

    def post(self, request):
        base_url, _model, api_key, error_response = _resolve_credentials(request)
        if error_response:
            return error_response

        # Endpoint calls block; keep them off the request thread.
        result = async_to_sync(_in_thread)(discover_models, base_url, api_key)
        return Response(result, status=status.HTTP_200_OK)


class UserAIProviderTestEndpoint(BaseAPIView):
    """Prove a provider works by running a real completion against it."""

    def post(self, request):
        base_url, model, api_key, error_response = _resolve_credentials(request)
        if error_response:
            return error_response

        result = async_to_sync(_in_thread)(test_provider, base_url, api_key, model)
        return Response(result, status=status.HTTP_200_OK)


async def _in_thread(func, *args):
    """Run a blocking provider call in the shared thread pool."""
    from asgiref.sync import sync_to_async

    return await sync_to_async(func, thread_sensitive=False)(*args)


# Human-facing labels for the settings screen. Kept next to the API so the UI
# never has to hardcode tool names, and so a new tool must be described here.
COPILOT_TOOL_CATALOGUE = {
    "search_work_items": {"label": "Search work items", "kind": "read"},
    "find_similar": {"label": "Find similar work items (duplicate detection)", "kind": "read"},
    "get_work_item": {"label": "Read a work item", "kind": "read"},
    "list_projects": {"label": "List projects", "kind": "read"},
    "get_project_context": {"label": "Read project context", "kind": "read"},
    "search_pages": {"label": "Search pages", "kind": "read"},
    "read_page": {"label": "Read a whole page (body and comments)", "kind": "read"},
    "extract_document_structure": {
        "label": "Extract a document's structure (candidate modules and tasks)",
        "kind": "read",
    },
    "read_attachment": {"label": "Read a chat attachment", "kind": "read"},
    "document_outline": {"label": "List a stored document's sections", "kind": "read"},
    "document_read": {"label": "Read a section of a stored document", "kind": "read"},
    "document_find": {"label": "Find text in a stored document", "kind": "read"},
    "document_quote": {"label": "Copy a section of a stored document verbatim", "kind": "read"},
    "create_work_item": {"label": "Create work items", "kind": "write"},
    "create_work_items": {"label": "Create several work items from a document", "kind": "write"},
    "update_work_item": {"label": "Update work items", "kind": "write"},
    "create_page": {"label": "Create pages", "kind": "write"},
    "add_work_items_to_module": {"label": "Add work items to modules", "kind": "write"},
    "create_work_items_from_table": {
        "label": "Create work items from a tasks table",
        "kind": "write",
    },
    "read_work_item": {"label": "Read a whole work item (description, comments, sub-items)", "kind": "read"},
    "vault_list": {"label": "List the project vault's folders and files", "kind": "read"},
    "vault_search": {"label": "Search vault file and folder names", "kind": "read"},
    "vault_file_info": {"label": "Read a vault file's details", "kind": "read"},
    "vault_read_file": {"label": "Read a vault file's contents", "kind": "read"},
    "vault_create_folder": {"label": "Create vault folders", "kind": "write"},
    "vault_save_file": {"label": "Save files to the vault", "kind": "write"},
    "vault_rename": {"label": "Rename vault files and folders", "kind": "write"},
    "vault_move": {"label": "Move vault files and folders", "kind": "write"},
    "vault_delete": {"label": "Delete vault files and folders", "kind": "destructive"},
    "list_work_item_comments": {"label": "Read a work item's comments", "kind": "read"},
    "add_work_item_comment": {"label": "Comment on work items", "kind": "write"},
    "list_threads": {"label": "List comment threads on work items and pages", "kind": "read"},
    "add_anchored_comment": {"label": "Comment on a work item's text", "kind": "write"},
    "resolve_thread": {"label": "Resolve comment threads", "kind": "write"},
    "reply_to_thread": {"label": "Reply to comment threads", "kind": "write"},
    "edit_work_item_comment": {"label": "Edit a work item comment", "kind": "write"},
    "delete_work_item_comment": {"label": "Delete work item comments", "kind": "destructive"},
    "add_comment_attachment": {"label": "Attach vault files to work item comments", "kind": "write"},
    "add_work_item_comment_reaction": {"label": "React to work item comments", "kind": "write"},
    "remove_work_item_comment_reaction": {"label": "Remove a reaction from a work item comment", "kind": "write"},
    "insert_visual": {"label": "Write Mermaid diagrams, charts and HTML visuals into documents", "kind": "write"},
    "insert_html_block": {
        "label": "Write HTML visuals into a work item (deprecated: use insert_visual)",
        "kind": "write",
    },
    "archive_work_item": {"label": "Archive work items (reversible)", "kind": "destructive"},
    "delete_work_item": {"label": "Delete work items", "kind": "destructive"},
    "archive_work_items": {"label": "Archive several work items at once (reversible)", "kind": "destructive"},
    "delete_work_items": {"label": "Delete several work items at once", "kind": "destructive"},
    "restore_work_item": {"label": "Restore archived work items", "kind": "write"},
    "update_work_items": {"label": "Bulk-edit several work items at once", "kind": "write"},
    "restore_work_item_description": {
        "label": "Restore an older description of a work item",
        "kind": "destructive",
    },
    "add_work_item_relation": {
        "label": "Relate work items (blocks, blocked by, duplicate, relates to)",
        "kind": "write",
    },
    "remove_work_item_relation": {"label": "Remove a work item relation", "kind": "write"},
    "add_work_item_link": {"label": "Add links to work items", "kind": "write"},
    "add_work_item_attachment": {"label": "Attach vault files to work items", "kind": "write"},
    "add_work_item_reaction": {"label": "React to work items", "kind": "write"},
    "remove_work_item_reaction": {"label": "Remove a reaction from a work item", "kind": "write"},
    "add_work_item_subscribers": {"label": "Subscribe members to work items", "kind": "write"},
    "remove_work_item_subscribers": {"label": "Unsubscribe members from work items", "kind": "write"},
    "list_work_item_activity": {"label": "Read a work item's activity history", "kind": "read"},
    "list_work_item_versions": {"label": "Read a work item's version history", "kind": "read"},
    "list_work_item_description_versions": {
        "label": "Read a work item's saved description versions",
        "kind": "read",
    },
    "list_archived_work_items": {"label": "List archived work items", "kind": "read"},
    "list_deleted_work_items": {"label": "List deleted (trashed) work items", "kind": "read"},
    "list_page_versions": {"label": "List a page's saved versions", "kind": "read"},
    "list_page_comments": {"label": "Read a page's comments", "kind": "read"},
    "add_page_comment": {"label": "Comment on pages", "kind": "write"},
    "edit_page_comment": {"label": "Edit a page comment", "kind": "write"},
    "delete_page_comment": {"label": "Delete page comments", "kind": "destructive"},
    "set_page_comment_resolved": {"label": "Resolve page comment threads", "kind": "write"},
    "attach_file_to_page": {"label": "Attach vault files to pages and page comments", "kind": "write"},
    # Modules
    "create_module": {"label": "Create modules", "kind": "write"},
    "create_modules": {"label": "Create several modules at once", "kind": "write"},
    "update_module": {"label": "Edit modules (status, lead, members)", "kind": "write"},
    "add_module_link": {"label": "Add links to modules", "kind": "write"},
    "remove_module_link": {"label": "Remove a link from a module", "kind": "write"},
    "get_module_page": {"label": "Read a module's page", "kind": "read"},
    "create_module_page": {"label": "Create a module's page (blank or from a template)", "kind": "write"},
    "link_module_page": {"label": "Link a page to a module", "kind": "write"},
    "unlink_module_page": {"label": "Unlink a page from a module", "kind": "write"},
    "remove_work_items_from_module": {"label": "Remove work items from modules", "kind": "write"},
    "move_work_items": {"label": "Move work items between modules", "kind": "write"},
    "move_work_items_to_project": {"label": "Move work items between projects", "kind": "write"},
    "restore_module": {"label": "Restore archived modules", "kind": "write"},
    "archive_module": {"label": "Archive modules (reversible)", "kind": "destructive"},
    "delete_module": {"label": "Delete modules", "kind": "destructive"},
    # Cycles
    "create_cycle": {"label": "Create cycles", "kind": "write"},
    "update_cycle": {"label": "Edit cycles (name, description, dates)", "kind": "write"},
    "add_work_items_to_cycle": {"label": "Add work items to cycles", "kind": "write"},
    "remove_work_items_from_cycle": {"label": "Remove work items from cycles", "kind": "write"},
    "transfer_unfinished_work": {"label": "Transfer unfinished work to another cycle", "kind": "write"},
    "restore_cycle": {"label": "Restore archived cycles", "kind": "write"},
    "archive_cycle": {"label": "Archive cycles (reversible)", "kind": "destructive"},
    "get_cycle_progress": {"label": "Read a cycle's progress", "kind": "read"},
    # Analytics
    "aggregate_work_items": {"label": "Aggregate work items (counts and estimate sums)", "kind": "read"},
    "work_item_velocity": {"label": "Work-item velocity (completed per cycle)", "kind": "read"},
    "cycle_burndown": {"label": "Cycle burndown (remaining vs completed)", "kind": "read"},
    "assignee_workload": {"label": "Assignee workload (open items per member)", "kind": "read"},
    "overdue_work_items": {"label": "Overdue work items", "kind": "read"},
    "work_item_trend": {"label": "Created vs completed trend", "kind": "read"},
    # Intake / inbox triage
    "accept_intake_item": {"label": "Accept intake items", "kind": "write"},
    "decline_intake_item": {"label": "Decline intake items", "kind": "write"},
    "snooze_intake_item": {"label": "Snooze intake items", "kind": "write"},
    "mark_intake_duplicate": {"label": "Mark intake items as duplicates", "kind": "write"},
    # Saved views
    "create_view": {"label": "Create saved views", "kind": "write"},
    "update_view": {"label": "Edit saved views (filters, grouping)", "kind": "write"},
    "delete_view": {"label": "Delete saved views", "kind": "destructive"},
    # Labels, states and estimates (project settings)
    "create_label": {"label": "Create labels", "kind": "write"},
    "update_label": {"label": "Edit labels", "kind": "write"},
    "delete_label": {"label": "Delete labels", "kind": "destructive"},
    "create_state": {"label": "Create workflow states", "kind": "write"},
    "update_state": {"label": "Edit workflow states", "kind": "write"},
    "delete_state": {"label": "Delete workflow states", "kind": "destructive"},
    "create_estimate_point": {"label": "Add estimate points", "kind": "write"},
    "update_estimate_point": {"label": "Edit estimate points", "kind": "write"},
    # Pages
    "update_page": {"label": "Edit pages", "kind": "write"},
    "append_page_section": {"label": "Append a section to a page", "kind": "write"},
    "duplicate_page": {"label": "Duplicate pages", "kind": "write"},
    "set_page_lock": {"label": "Lock or unlock pages", "kind": "write"},
    "set_page_access": {"label": "Make pages private or public", "kind": "write"},
    "restore_page_version": {"label": "Restore an older version of a page", "kind": "destructive"},
    "archive_page": {"label": "Archive pages (reversible)", "kind": "destructive"},
    "delete_page": {"label": "Delete pages", "kind": "destructive"},
    # Stickies, quick links and drafts
    "create_sticky": {"label": "Create sticky notes", "kind": "write"},
    "update_sticky": {"label": "Edit sticky notes", "kind": "write"},
    "sticky_to_work_item": {"label": "Turn a sticky note into a work item", "kind": "write"},
    "delete_sticky": {"label": "Delete sticky notes", "kind": "destructive"},
    "create_quick_link": {"label": "Add quick links", "kind": "write"},
    "update_quick_link": {"label": "Edit quick links", "kind": "write"},
    "delete_quick_link": {"label": "Delete quick links", "kind": "destructive"},
    "create_draft": {"label": "Create draft work items", "kind": "write"},
    "update_draft": {"label": "Edit draft work items", "kind": "write"},
    "draft_to_work_item": {"label": "Turn a draft into a work item", "kind": "write"},
    "delete_draft": {"label": "Delete draft work items", "kind": "destructive"},
    # Notifications
    "list_notifications": {"label": "List notifications", "kind": "read"},
    "unread_notifications": {"label": "Summarise unread notifications", "kind": "read"},
    "get_notification": {"label": "Read one notification", "kind": "read"},
    "mark_notification_read": {"label": "Mark a notification read", "kind": "write"},
    "mark_all_notifications_read": {"label": "Mark all notifications read", "kind": "write"},
    "archive_notification": {"label": "Archive notifications", "kind": "write"},
    "unarchive_notification": {"label": "Unarchive notifications", "kind": "write"},
    "snooze_notification": {"label": "Snooze notifications", "kind": "write"},
    # Projects (workspace admins only)
    "create_project": {"label": "Create projects", "kind": "write"},
    "update_project": {"label": "Edit projects (name, identifier, settings, switches)", "kind": "write"},
    "restore_project": {"label": "Restore archived projects", "kind": "write"},
    "archive_project": {"label": "Archive projects (reversible)", "kind": "destructive"},
    "add_project_members": {"label": "Add members to projects", "kind": "write"},
    "invite_project_members": {"label": "Invite members to projects by email", "kind": "write"},
    "remove_project_members": {"label": "Remove members from projects", "kind": "destructive"},
    "change_project_member_role": {"label": "Change a member's project role", "kind": "write"},
    # Exports
    "export_work_items": {"label": "Export work items (csv, xlsx, json)", "kind": "write"},
    "list_exports": {"label": "List exports and their status", "kind": "read"},
    "get_export": {"label": "Read one export's status and reason", "kind": "read"},
    # Webhooks (workspace admins only)
    "list_webhooks": {"label": "List webhooks", "kind": "read"},
    "list_webhook_deliveries": {"label": "View a webhook's recent deliveries", "kind": "read"},
    "create_webhook": {"label": "Create webhooks", "kind": "destructive"},
    "update_webhook": {"label": "Edit webhooks", "kind": "destructive"},
    "enable_webhook": {"label": "Enable webhooks", "kind": "write"},
    "disable_webhook": {"label": "Disable webhooks", "kind": "write"},
    "delete_webhook": {"label": "Delete webhooks", "kind": "destructive"},
    # Document templates
    "list_templates": {"label": "List document templates", "kind": "read"},
    "get_template": {"label": "Read a template's sections and prompts", "kind": "read"},
    "list_template_flags": {"label": "List a generated document's flags", "kind": "read"},
    "create_document_from_template": {
        "label": "Create a document from a template and a source",
        "kind": "write",
    },
    "apply_template": {"label": "Create a work item or page from a template", "kind": "write"},
    "apply_template_to_many": {"label": "Apply a template to many work items or pages", "kind": "write"},
    "fill_empty_sections": {"label": "Fill a template's empty sections from a document", "kind": "write"},
    "convert_to_template": {"label": "Convert a work item or page into its template", "kind": "write"},
    "convert_to_template_to_many": {
        "label": "Convert many work items or pages into their template",
        "kind": "write",
    },
    "regenerate_template_section": {"label": "Regenerate a templated section", "kind": "write"},
    "edit_template_card": {"label": "Edit a templated card", "kind": "write"},
    "edit_template_row": {"label": "Edit a templated table row", "kind": "write"},
    # Authoring document templates (project settings; admins)
    "create_template": {"label": "Create document templates", "kind": "write"},
    "update_template": {"label": "Edit document templates (name, rules, default)", "kind": "write"},
    "duplicate_template": {"label": "Duplicate document templates", "kind": "write"},
    "delete_template": {"label": "Delete document templates", "kind": "destructive"},
    "add_template_section": {"label": "Add template sections", "kind": "write"},
    "update_template_section": {"label": "Edit template sections (prompts, blocks)", "kind": "write"},
    "delete_template_section": {"label": "Delete template sections", "kind": "write"},
    "reorder_template_sections": {"label": "Reorder template sections", "kind": "write"},
    # Personal memory
    "remember": {"label": "Remember something about you", "kind": "write"},
    "forget": {"label": "Forget something it remembered about you", "kind": "write"},
    # Proactive agents: managing a rule from chat
    "create_agent_rule": {"label": "Create a proactive agent from words", "kind": "write"},
    "update_agent_rule": {"label": "Change a proactive agent", "kind": "write"},
    "pause_agent_rule": {"label": "Pause or resume a proactive agent", "kind": "write"},
    "delete_agent_rule": {"label": "Delete a proactive agent", "kind": "destructive"},
}


class WorkspaceAISettingsEndpoint(BaseAPIView):
    """Copilot tool permissions for a workspace.

    Workspace admins control these because they change what the copilot can do
    to data everyone shares.
    """

    def _payload(self, workspace):
        from plane.utils.ai_copilot import disabled_tools_for
        from plane.utils.copilot_registry import (
            REGISTRY,
            entity_write_tools,
            read_disabled_entities,
            write_disabled_entities,
        )

        settings = workspace.ai_settings or {}
        # One source of truth for "may this run": the same function the agent
        # uses, so the screen can never claim a tool is on while it is off.
        off = disabled_tools_for(workspace)
        read_off = read_disabled_entities(workspace)
        write_off = write_disabled_entities(workspace)
        return {
            "tools": [
                {
                    **meta,
                    "key": key,
                    "enabled": key not in off,
                    "requires_opt_in": meta.get("kind") == "destructive"
                    and key not in (settings.get("enabled_destructive_tools") or []),
                }
                for key, meta in COPILOT_TOOL_CATALOGUE.items()
            ],
            # One row per registry entity, with the read switch (and, for
            # writable entities, the write switch) the Copilot is allowed today.
            "entities": [
                {
                    "key": spec.key,
                    "label": spec.label,
                    "scope": spec.scope,
                    "writable": not spec.read_only,
                    "read_enabled": spec.key not in read_off,
                    "write_enabled": not spec.read_only and spec.key not in write_off,
                    "write_tools": sorted(entity_write_tools(spec.key)),
                }
                for spec in REGISTRY.values()
            ],
            # Daily token budgets (None = unlimited), so the settings screen can
            # show and edit them. Blank means the provider's default limit.
            "token_budget": settings.get(WORKSPACE_TOKEN_BUDGET_KEY),
            "user_token_budget": settings.get(USER_TOKEN_BUDGET_KEY),
            # Plan grouping thresholds and the hard per-change item cap, so the
            # settings screen can show and edit them.
            "plan_threshold_cards": settings.get("plan_threshold_cards"),
            "plan_threshold_items": settings.get("plan_threshold_items"),
            "max_items_per_change": settings.get("max_items_per_change"),
            # Search by meaning: the per-workspace switch plus the shared model
            # registry status (see plane.utils.copilot_embedding).
            "search_by_meaning": copilot_embedding.workspace_embedding_info(workspace),
        }

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def get(self, request, slug):
        workspace = Workspace.objects.filter(slug=slug).first()
        if not workspace:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)
        return Response(self._payload(workspace), status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    def patch(self, request, slug):
        from plane.utils.copilot_registry import REGISTRY, WRITABLE_ENTITY_KEYS

        workspace = Workspace.objects.filter(slug=slug).first()
        if not workspace:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        enabled = request.data.get("enabled_tools")
        if enabled is not None and not isinstance(enabled, list):
            return Response({"error": "enabled_tools must be a list"}, status=status.HTTP_400_BAD_REQUEST)

        next_settings = {
            **(workspace.ai_settings or {}),
        }

        # Tool switches are optional so a client that only edits one setting
        # (for example the search-by-meaning switch) keeps working. When the
        # enabled set is present, store the disabled set, not the enabled one: a
        # tool added later stays on for this workspace instead of silently
        # defaulting off. Destructive tools are the exception, so their opt-in
        # is recorded explicitly.
        if enabled is not None:
            unknown = [tool for tool in enabled if tool not in COPILOT_TOOL_CATALOGUE]
            if unknown:
                return Response(
                    {"error": f"Unknown tool(s): {', '.join(unknown)}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            next_settings["disabled_tools"] = sorted(set(COPILOT_TOOL_CATALOGUE) - set(enabled))
            next_settings["enabled_destructive_tools"] = sorted(
                tool for tool in enabled if COPILOT_TOOL_CATALOGUE.get(tool, {}).get("kind") == "destructive"
            )

        # Entity-level switches are optional so the original tool-only payload
        # keeps working. Both store the disabled set, mirroring enabled_tools.
        read_entities = request.data.get("read_entities")
        if read_entities is not None:
            if not isinstance(read_entities, list):
                return Response({"error": "read_entities must be a list"}, status=status.HTTP_400_BAD_REQUEST)
            unknown_entities = [key for key in read_entities if key not in REGISTRY]
            if unknown_entities:
                return Response(
                    {"error": f"Unknown entity or entities: {', '.join(unknown_entities)}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            next_settings["disabled_read_entities"] = sorted(set(REGISTRY) - set(read_entities))

        write_entities = request.data.get("write_entities")
        if write_entities is not None:
            if not isinstance(write_entities, list):
                return Response({"error": "write_entities must be a list"}, status=status.HTTP_400_BAD_REQUEST)
            unknown_entities = [key for key in write_entities if key not in WRITABLE_ENTITY_KEYS]
            if unknown_entities:
                return Response(
                    {"error": f"Unknown or read-only entity in write_entities: {', '.join(unknown_entities)}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            next_settings["disabled_write_entities"] = sorted(set(WRITABLE_ENTITY_KEYS) - set(write_entities))

        # Record the two daily token budgets (None = unlimited) alongside the
        # tool switches. The keys match ``plane.utils.copilot_usage``.
        token_budget, user_token_budget, budget_error = _parse_budgets(request.data)
        if budget_error is not None:
            return Response({"error": budget_error}, status=status.HTTP_400_BAD_REQUEST)
        if WORKSPACE_TOKEN_BUDGET_KEY in request.data or token_budget is not None:
            next_settings[WORKSPACE_TOKEN_BUDGET_KEY] = token_budget
        if USER_TOKEN_BUDGET_KEY in request.data or user_token_budget is not None:
            next_settings[USER_TOKEN_BUDGET_KEY] = user_token_budget

        # Plan grouping thresholds and the hard per-change item cap. Each is a
        # positive whole number; blank/absent leaves the current value untouched.
        for key in ("plan_threshold_cards", "plan_threshold_items", "max_items_per_change"):
            if key not in request.data:
                continue
            raw = request.data.get(key)
            if raw in (None, ""):
                next_settings.pop(key, None)
                continue
            if isinstance(raw, bool):
                return Response({"error": f"{key} must be a whole number"}, status=status.HTTP_400_BAD_REQUEST)
            try:
                number = int(raw)
            except (TypeError, ValueError):
                return Response({"error": f"{key} must be a whole number"}, status=status.HTTP_400_BAD_REQUEST)
            if number < 1:
                return Response({"error": f"{key} must be at least 1"}, status=status.HTTP_400_BAD_REQUEST)
            next_settings[key] = number

        # Search by meaning: the per-workspace on/off switch. Optional so the
        # existing tool/entity payload keeps working; the model itself is shared
        # across the instance and managed by the dedicated endpoints below.
        if "search_by_meaning" in request.data:
            value = request.data.get("search_by_meaning")
            if not isinstance(value, bool):
                return Response({"error": "search_by_meaning must be a boolean"}, status=status.HTTP_400_BAD_REQUEST)
            next_settings[copilot_embedding.SEARCH_BY_MEANING_KEY] = value

        workspace.ai_settings = next_settings
        workspace.save(update_fields=["ai_settings", "updated_at"])
        return Response(self._payload(workspace), status=status.HTTP_200_OK)


class SearchByMeaningBase(BaseAPIView):
    """Shared helpers for the search-by-meaning endpoints.

    All of these are workspace-admin only: they change the shared embedding
    model registry (or turn the feature off for everyone in the workspace), so
    a member must not be able to reach them.
    """

    def _workspace(self, slug):
        return Workspace.objects.filter(slug=slug).first()


class WorkspaceSearchByMeaningDownloadEndpoint(SearchByMeaningBase):
    """Download the recommended local embedding model in the background."""

    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    def post(self, request, slug):
        workspace = self._workspace(slug)
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        from plane.bgtasks.embedding_model_task import download_embedding_model

        # Mark the model "downloading" synchronously so the settings screen
        # reflects it immediately; the task then does the actual download and
        # flips it to "ready" (or "error") as it runs.
        model, _ = EmbeddingModel.objects.get_or_create(
            name=copilot_embedding.BUNDLED_LOCAL_MODEL,
            defaults={"source": EmbeddingModel.SOURCE_LOCAL},
        )
        model.source = EmbeddingModel.SOURCE_LOCAL
        model.status = EmbeddingModel.STATUS_DOWNLOADING
        model.error = ""
        model.save(update_fields=["source", "status", "error", "updated_at"])

        download_embedding_model.delay(copilot_embedding.BUNDLED_LOCAL_MODEL)
        return Response(
            {"search_by_meaning": copilot_embedding.workspace_embedding_info(workspace)},
            status=status.HTTP_202_ACCEPTED,
        )


class WorkspaceSearchByMeaningRemoveEndpoint(SearchByMeaningBase):
    """Turn search-by-meaning off and drop the workspace's stored vectors.

    Schedules the (shared) local model's files for deletion and clears the
    workspace index, so the copilot falls back to keyword search immediately.
    """

    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    def post(self, request, slug):
        workspace = self._workspace(slug)
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        copilot_embedding.clear_workspace_index(workspace)

        model = EmbeddingModel.objects.filter(source=EmbeddingModel.SOURCE_LOCAL).first()
        if model is not None:
            from plane.bgtasks.embedding_model_task import remove_embedding_model

            remove_embedding_model.delay(model.name)

        return Response(
            {"search_by_meaning": copilot_embedding.workspace_embedding_info(workspace)},
            status=status.HTTP_200_OK,
        )


class WorkspaceSearchByMeaningRemoteEndpoint(SearchByMeaningBase):
    """Configure a remote OpenAI-compatible embedding endpoint.

    Saves ``base_url`` + ``model`` + ``api_key`` on the shared registry row and
    proves it works (recording the vector dimensionality) before marking it
    ready; the key is encrypted like a provider key.
    """

    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    def post(self, request, slug):
        workspace = self._workspace(slug)
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        base_url = (request.data.get("base_url") or "").strip()
        model_name = (request.data.get("model") or "").strip()
        api_key = request.data.get("api_key") or ""
        if not base_url:
            return Response({"error": "A base URL is required"}, status=status.HTTP_400_BAD_REQUEST)
        if not model_name:
            return Response({"error": "A model is required"}, status=status.HTTP_400_BAD_REQUEST)

        result = async_to_sync(_in_thread)(copilot_embedding.test_remote, base_url, api_key, model_name)
        if not result.get("ok"):
            return Response(
                {"error": result.get("error") or "Could not reach the endpoint"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from plane.license.utils.encryption import encrypt_data

        row, _ = EmbeddingModel.objects.get_or_create(
            name=model_name,
            defaults={"source": EmbeddingModel.SOURCE_REMOTE},
        )
        row.source = EmbeddingModel.SOURCE_REMOTE
        row.base_url = base_url
        row.api_key_encrypted = encrypt_data(api_key) if api_key else ""
        row.dims = result.get("dims")
        row.status = EmbeddingModel.STATUS_READY
        row.size_on_disk = 0
        row.error = ""
        row.save()

        return Response(
            {"search_by_meaning": copilot_embedding.workspace_embedding_info(workspace)},
            status=status.HTTP_200_OK,
        )


class WorkspaceSearchByMeaningTestEndpoint(SearchByMeaningBase):
    """Prove a remote embedding endpoint works and report its dims."""

    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    def post(self, request, slug):
        workspace = self._workspace(slug)
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        model = EmbeddingModel.objects.filter(source=EmbeddingModel.SOURCE_REMOTE).first()
        base_url = (request.data.get("base_url") or (model.base_url if model else "")).strip()
        model_name = (request.data.get("model") or (model.name if model else "")).strip()
        api_key = request.data.get("api_key") or ""
        if model is not None and not request.data.get("api_key") and not request.data.get("base_url"):
            api_key = decrypt_data(model.api_key_encrypted) if model.api_key_encrypted else ""

        if not base_url:
            return Response({"error": "A base URL is required"}, status=status.HTTP_400_BAD_REQUEST)

        result = async_to_sync(_in_thread)(copilot_embedding.test_remote, base_url, api_key, model_name)
        return Response(result, status=status.HTTP_200_OK)


class CopilotSessionView(BaseAPIView):
    """Shared parsing and serialisation for the copilot session endpoints.

    The client owns the transcript and sends a full snapshot after each turn;
    the server is a dumb store keyed by (user, workspace). A session is the
    user's *active* chat (at most one per workspace) or an *archived* past chat
    kept non-destructively for the history list.
    """

    MAX_MESSAGES = 200
    MAX_MESSAGE_LENGTH = 8000
    # Bounds on a turn's thinking timeline: enough for a long turn's thoughts and
    # steps, small enough that saving a chat stays cheap.
    MAX_THINKING_ENTRIES = 120
    TITLE_LENGTH = 120
    # Card and read-result payloads are bounded so a huge or malformed replay
    # from an old client cannot bloat the row.
    MAX_CARDS_PER_MESSAGE = 20
    MAX_TOOL_RESULTS_PER_MESSAGE = 40

    def _scope(self, slug):
        """Every session the current user owns in this workspace (live only)."""
        return CopilotSession.objects.filter(
            user=self.request.user,
            workspace__slug=slug,
            deleted_at__isnull=True,
        )

    def _live_session(self, slug):
        """The queryset for the workspace's active session (at most one row).

        Returns a queryset, not a model instance, so callers can add
        ``select_for_update()`` inside a transaction. Call ``.first()`` to get
        the session itself.
        """
        return self._scope(slug).filter(is_archived=False)

    def _owned_session(self, slug, session_id):
        return self._scope(slug).filter(pk=session_id).first()

    def _sanitize_cards(self, raw) -> list[dict]:
        """Keep only the card fields the panel renders, with a bounded state.

        A card from an older client may have any shape; here every field is
        preserved as-is except the status, which is clamped to the states the
        panel understands so a stale status cannot render as nothing.
        """
        if not isinstance(raw, list):
            return []
        valid_status = ("waiting", "approved", "rejected", "failed", "expired", "pending", "skipped")
        cards = []
        for entry in raw[: self.MAX_CARDS_PER_MESSAGE]:
            if not isinstance(entry, dict):
                continue
            card = {
                "id": entry.get("id"),
                "tool": entry.get("tool"),
                "arguments": entry.get("arguments") if isinstance(entry.get("arguments"), dict) else {},
                "description": entry.get("description"),
            }
            status = entry.get("status")
            if status not in valid_status:
                status = "pending"
            card["status"] = status
            # The proposal timestamp drives the card's expiry countdown; kept so a
            # reload restores the same deadline instead of restarting the clock.
            proposed_at = entry.get("proposed_at")
            if isinstance(proposed_at, str) and proposed_at:
                card["proposed_at"] = proposed_at
            error = entry.get("error")
            if isinstance(error, str) and error:
                card["error"] = error
            # The executed result, kept verbatim for the "see what ran" detail.
            result = entry.get("result")
            if isinstance(result, dict):
                card["result"] = result
            # Whether the server already applied this write; kept so a retry of
            # a failed continuation never runs it twice.
            applied = entry.get("applied")
            if applied is True:
                card["applied"] = applied
            if card["id"]:
                cards.append(card)
        return cards

    def _sanitize_tool_results(self, raw) -> list[dict]:
        if not isinstance(raw, list):
            return []
        results = []
        for entry in raw[: self.MAX_TOOL_RESULTS_PER_MESSAGE]:
            if not isinstance(entry, dict):
                continue
            record = {
                "id": entry.get("id"),
                "tool": entry.get("tool"),
                # Kept so a reloaded card can still reconstruct the read call
                # faithfully when its approval resumes the turn.
                "arguments": entry.get("arguments") if isinstance(entry.get("arguments"), dict) else {},
                "result": entry.get("result") if isinstance(entry.get("result"), dict) else {},
            }
            if record["id"] and record["tool"]:
                results.append(record)
        return results

    def _sanitize_messages(self, raw):
        """Validate and trim a full snapshot.

        Returns ``(sanitized, error_message)``: ``sanitized`` is a list of
        ``(role, content, cards, tool_results, error, client_id, trace_id)``
        tuples, or ``None`` when ``error_message`` describes why the payload is
        invalid. ``client_id`` and ``trace_id`` are round-tripped so a message's
        stable identity and its trace survive the row-replacing snapshot.
        """
        if not isinstance(raw, list):
            return None, "messages must be a list"
        sanitized = []
        for message in raw[-self.MAX_MESSAGES :]:
            if not isinstance(message, dict):
                return None, "messages must be a list of objects"
            role = message.get("role")
            content = message.get("content")
            if role not in (CopilotMessage.ROLE_USER, CopilotMessage.ROLE_ASSISTANT):
                return None, "Invalid message role"
            if not isinstance(content, str):
                return None, "Invalid message content"
            error = message.get("error")
            client_id = message.get("id")
            trace_id = message.get("trace_id")
            # The model (and provider) the turn ran on, round-tripped so the
            # snapshot save does not drop the "Switched to <model>" line.
            model = message.get("model")
            provider_id = message.get("provider_id")
            sanitized.append(
                {
                    "role": role,
                    "content": content[: self.MAX_MESSAGE_LENGTH],
                    "cards": self._sanitize_cards(message.get("cards")),
                    "tool_results": self._sanitize_tool_results(message.get("tool_results")),
                    "error": error[: self.MAX_MESSAGE_LENGTH] if isinstance(error, str) else "",
                    "client_id": client_id[:255] if isinstance(client_id, str) else "",
                    "trace_id": trace_id[:64] if isinstance(trace_id, str) else "",
                    # The turn's thinking timeline, display-only. The model never
                    # reads it back: it is not part of ``content``.
                    "thinking": self._sanitize_thinking(message.get("thinking")),
                    "model": model[:255] if isinstance(model, str) else "",
                    "provider_id": provider_id[:255] if isinstance(provider_id, str) else "",
                }
            )
        return sanitized, None

    def _sanitize_thinking(self, raw) -> list[dict]:
        """Keep a turn's thinking timeline, bounded and display-ready.

        Only ``thought`` and ``step`` entries survive, with their text capped: a
        thinking block is a caption, not a second answer, and a client cannot
        turn it into anything the panel will render as markup.
        """
        if not isinstance(raw, list):
            return []
        entries = []
        for item in raw[-self.MAX_THINKING_ENTRIES :]:
            if not isinstance(item, dict):
                continue
            kind = item.get("kind")
            text = item.get("text")
            if kind not in ("thought", "step") or not isinstance(text, str) or not text.strip():
                continue
            entry = {"kind": kind, "text": text[:2000]}
            if kind == "thought" and isinstance(item.get("seconds"), int):
                entry["seconds"] = max(0, item["seconds"])
            entries.append(entry)
        return entries

    def _message_payloads(self, session) -> list[dict]:
        proposals = self._proposal_map(session)
        feedback = self._feedback_map(session)
        messages = []
        for message in session.messages.order_by("sequence", "created_at"):
            entry = {
                "role": message.role,
                "content": message.content,
            }
            # The message's stable client id, so the panel can key its thumbs and
            # reload the exact message it rated. Only emitted when the client
            # round-tripped one, so a plain transcript round-trips byte-for-byte.
            if message.client_id:
                entry["id"] = message.client_id
            if message.trace_id:
                entry["trace_id"] = message.trace_id
            # Only non-empty cards / tool results are serialised, mirroring the
            # ``error`` key below: a plain message round-trips exactly, and the
            # client already treats a missing key as an empty list.
            cards = self._sanitize_cards(message.cards)
            if cards:
                entry["cards"] = self._overlay_proposals(cards, proposals)
            tool_results = self._sanitize_tool_results(message.tool_results)
            if tool_results:
                entry["tool_results"] = tool_results
            # The turn's thinking timeline, so a reload shows it collapsed
            # instead of losing what the model was working through.
            thinking = self._sanitize_thinking(message.thinking)
            if thinking:
                entry["thinking"] = thinking
            # The current user's rating on this message, if any, so the panel
            # restores the pressed thumb after a reload.
            rated = feedback.get(message.client_id) if message.client_id else None
            if rated:
                entry["feedback"] = rated
            # Only a non-empty failure is serialised, so messages never carry an
            # ``error`` key unless the turn actually failed.
            if message.error:
                entry["error"] = message.error
            # The assistant message's own fence layout is recomputed from its
            # content: the chat draws a ```mermaid or ```html fence inline on a
            # reload exactly as it did while streaming. Nothing is stored twice.
            if message.role == CopilotMessage.ROLE_ASSISTANT and "```" in message.content:
                entry["visuals"] = visual_fences(message.content)
            # The turn's server-stamped timing, so a reload renders the same
            # "Worked for Ns" as the live run (not a re-computed wall-clock).
            if message.started_at:
                entry["started_at"] = message.started_at.isoformat()
            if message.finished_at:
                entry["finished_at"] = message.finished_at.isoformat()
            if message.duration_seconds:
                entry["duration_seconds"] = message.duration_seconds
            # The model the turn ran on (and the provider id), so a reload can
            # show the "Switched to <model>" line where the model changed.
            turn_meta = message.turn_meta if isinstance(message.turn_meta, dict) else {}
            if turn_meta.get("model"):
                entry["model"] = turn_meta["model"]
            if turn_meta.get("provider_id"):
                entry["provider_id"] = turn_meta["provider_id"]
            messages.append(entry)
        return messages

    def _feedback_map(self, session) -> dict:
        """The current user's feedback on this session's messages, keyed by id.

        Keyed by the message's stable client id (the id the panel's thumbs
        sends), so a reload restores the pressed thumb even after the snapshot
        replaced every message row.
        """
        rows = CopilotFeedback.objects.filter(session=session, user=self.request.user)
        return {
            row.client_message_id or "": {"rating": row.rating, "note": row.note}
            for row in rows
            if row.client_message_id
        }

    def _proposal_map(self, session) -> dict:
        """The session's proposals keyed by string id, for the status overlay.

        A card's ``id`` is a proposal uuid, so this is one bounded query that
        lets a reload report the true server status of every card instead of
        whatever the client last painted on it.
        """
        return {
            str(proposal.id): proposal
            for proposal in CopilotProposal.objects.filter(session=session, deleted_at__isnull=True)
        }

    def _overlay_proposals(self, cards: list[dict], proposals: dict) -> list[dict]:
        """Overlay each card's server-known proposal state onto the card.

        The client's own status is replaced with the proposal's for any card
        whose id matches a proposal row, so an optimistic "approved" the client
        painted before the write actually ran is corrected to the real state —
        including a proposal that expired or failed while the panel was closed.
        """
        overlaid = []
        for card in cards:
            proposal = proposals.get(str(card.get("id") or ""))
            if proposal is None:
                overlaid.append(card)
                continue
            card = dict(card)
            card["status"] = proposal_card_status(proposal.status)
            card["proposed_at"] = proposal.created_at.isoformat()
            card["expires_at"] = proposal.expires_at.isoformat()
            if proposal.preview_diff:
                card["preview_diff"] = proposal.preview_diff
            plan = proposal.undo_plan if isinstance(proposal.undo_plan, dict) else {}
            if proposal.status == CopilotProposal.STATUS_APPLIED:
                card["applied"] = True
                card["error"] = None
                card["undoable"] = plan.get("undoable") is True
                card["undone"] = proposal.undone_at is not None
            elif proposal.status == CopilotProposal.STATUS_FAILED:
                card["applied"] = False
                result = proposal.result if isinstance(proposal.result, dict) else {}
                card["error"] = result.get("error")
            elif proposal.status == CopilotProposal.STATUS_EXPIRED:
                card["applied"] = False
            if isinstance(proposal.result, dict) and proposal.result:
                card["result"] = proposal.result
            overlaid.append(card)
        return overlaid

    def _session_payload(self, session) -> dict:
        return {
            "session_id": str(session.id),
            "title": session.custom_title or session.title,
            "version": session.version,
            "is_archived": session.is_archived,
            "is_pinned": session.is_pinned,
            "summary_message_count": session.summary_message_count,
            "messages": self._message_payloads(session),
            "attachments": self._attachment_payloads(session),
            "documents": self._document_payloads(session),
        }

    def _document_payloads(self, session) -> list[dict]:
        """The session's stored documents, as ``{id, name, size, characters, outline}``.

        Kept on the session so the panel can restore the document chips and the
        side pane after a reload, and so a new chat starts empty.
        """
        from plane.db.models import CopilotDocument

        docs = CopilotDocument.objects.filter(session=session).order_by("created_at", "id")
        from plane.utils.copilot_documents import document_entry

        return [document_entry(doc) for doc in docs]

    def _attachment_payloads(self, session) -> list[dict]:
        """The session's chat attachments, as ``{id, name, type, size}`` entries.

        Kept on the session so the panel can restore the attachment chips and the
        "Files in this chat" list after a reload, and so a new chat starts empty.
        """
        from plane.db.models import FileAsset

        assets = FileAsset.objects.filter(
            session=session,
            entity_type=FileAsset.EntityTypeContext.COPILOT_ATTACHMENT,
            is_deleted=False,
            is_uploaded=True,
        ).order_by("created_at")
        entries = []
        for asset in assets:
            attributes = asset.attributes or {}
            entry = {
                "id": str(asset.id),
                "name": attributes.get("name") or "attachment",
                "type": attributes.get("type") or "",
                "size": asset.size or 0,
            }
            if attributes.get("characters") is not None:
                entry["characters"] = attributes["characters"]
            entries.append(entry)
        return entries

    def _apply_snapshot(self, session, sanitized) -> None:
        """Replace a session's messages and advance its concurrency version."""
        # Title from the first non-empty user message, never overwritten.
        first_user = next(
            (
                item["content"]
                for item in sanitized
                if item["role"] == CopilotMessage.ROLE_USER and item["content"].strip()
            ),
            "",
        )
        if first_user and not session.title:
            session.title = first_user[: self.TITLE_LENGTH]
        CopilotMessage.objects.filter(session=session).delete()
        CopilotMessage.objects.bulk_create(
            [
                CopilotMessage(
                    session=session,
                    sequence=index,
                    # The model/provider the turn ran on, folded into turn_meta so
                    # the snapshot save keeps the "Switched to <model>" line.
                    turn_meta=(
                        {"model": item["model"], "provider_id": item["provider_id"]}
                        if item.get("model") or item.get("provider_id")
                        else {}
                    ),
                    **{key: value for key, value in item.items() if key not in ("model", "provider_id")},
                )
                for index, item in enumerate(sanitized)
            ]
        )
        session.version += 1
        session.save(update_fields=["title", "version", "updated_at"])

    def _conflict_response(self, session):
        """A stale save: the session advanced in another tab since the client read it."""
        payload = self._session_payload(session)
        payload["code"] = "version_conflict"
        payload["error"] = "This conversation changed in another tab; the latest version was loaded instead."
        return Response(payload, status=status.HTTP_409_CONFLICT)

    def _create_active(self, slug, workspace) -> CopilotSession:
        """Create the workspace's active session, adopting one if a race lost."""
        try:
            return CopilotSession.objects.create(workspace=workspace, user=self.request.user)
        except IntegrityError:
            # Another request created the active session simultaneously; adopt it.
            session = self._scope(slug).filter(is_archived=False).select_for_update().first()
            if session is None:
                raise
            return session


class CopilotSessionEndpoint(CopilotSessionView):
    """The current user's *active* copilot conversation in a workspace."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def get(self, request, slug):
        session = self._live_session(slug).first()
        if session is None:
            return Response(
                {"session_id": None, "title": "", "version": 0, "is_archived": False, "messages": []},
                status=status.HTTP_200_OK,
            )
        return Response(self._session_payload(session), status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def put(self, request, slug):
        sanitized, error = self._sanitize_messages(request.data.get("messages"))
        if error:
            return Response({"error": error}, status=status.HTTP_400_BAD_REQUEST)

        # Optimistic concurrency: the client sends the version it last read. A
        # mismatched version means another tab wrote since, so this save is stale.
        requested_version = request.data.get("version")
        if requested_version is not None and not isinstance(requested_version, int):
            return Response({"error": "version must be an integer"}, status=status.HTTP_400_BAD_REQUEST)

        workspace = Workspace.objects.filter(slug=slug).first()
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        with transaction.atomic():
            session = self._live_session(slug).select_for_update().first()
            if session is None:
                session = self._create_active(slug, workspace)
            if requested_version is not None and requested_version != session.version:
                return self._conflict_response(session)
            self._apply_snapshot(session, sanitized)

        return Response(self._session_payload(session), status=status.HTTP_200_OK)


class CopilotSessionListEndpoint(CopilotSessionView):
    """List past chats and start a new one, archiving the active session non-destructively."""

    # Pinned chats sort above everything else, then newest activity first. The
    # original order is the stable tiebreak, so chats created in the same
    # instant still page without repeating or skipping a row.
    HISTORY_ORDER = ("-is_pinned", "-updated_at", "-created_at")
    DEFAULT_PAGE_SIZE = 20
    MAX_PAGE_SIZE = 50

    def _page_params(self, request):
        """Parse ``limit`` / ``offset``; ``None`` means "the whole list" (legacy)."""
        raw_limit = request.query_params.get("limit")
        raw_offset = request.query_params.get("offset")
        if raw_limit is None and raw_offset is None and request.query_params.get("page") is None:
            return None, 0, None
        try:
            limit = int(raw_limit) if raw_limit is not None else self.DEFAULT_PAGE_SIZE
            offset = int(raw_offset) if raw_offset is not None else 0
        except (TypeError, ValueError):
            return "init", 0, "limit and offset must be integers"
        if limit < 1:
            return "init", 0, "limit must be at least 1"
        if offset < 0:
            return "init", 0, "offset must not be negative"
        return min(limit, self.MAX_PAGE_SIZE), offset, None

    def _search_filter(self, queryset, term):
        """Narrow to chats whose title or any message contains ``term``.

        Matches case-insensitively in either the derived title or the user's own
        title, or in the text of any message in the chat (user or assistant), so
        searching remembers what was *said*, not just what the chat is called.
        """
        return queryset.filter(
            Q(title__icontains=term) | Q(custom_title__icontains=term) | Q(messages__content__icontains=term)
        ).distinct()

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def get(self, request, slug):
        limit, offset, error = self._page_params(request)
        if error:
            return Response({"error": error}, status=status.HTTP_400_BAD_REQUEST)

        sessions = (
            self._scope(slug)
            .annotate(message_count=Count("messages", distinct=True))
            # An empty active session has nothing to show in history.
            .filter(message_count__gt=0)
        )
        term = (request.query_params.get("search") or "").strip()
        if term:
            sessions = self._search_filter(sessions, term[: self.TITLE_LENGTH])
        sessions = sessions.order_by(*self.HISTORY_ORDER)

        total = sessions.count()
        page = sessions[offset : offset + limit] if limit is not None else sessions
        items = []
        for session in page:
            first_user = (
                session.messages.filter(role=CopilotMessage.ROLE_USER, content__gt="")
                .order_by("sequence")
                .values_list("content", flat=True)
                .first()
            )
            items.append(
                {
                    "id": str(session.id),
                    "title": session.custom_title or session.title or "Untitled",
                    "is_archived": session.is_archived,
                    "is_pinned": session.is_pinned,
                    "version": session.version,
                    "updated_at": session.updated_at.isoformat(),
                    "message_count": session.message_count,
                    "preview": (first_user or "")[: self.TITLE_LENGTH],
                }
            )
        response = {"sessions": items, "total": total}
        if limit is not None:
            response["limit"] = limit
            response["offset"] = offset
            response["has_more"] = offset + len(items) < total
        return Response(response, status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug):
        workspace = Workspace.objects.filter(slug=slug).first()
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        with transaction.atomic():
            live = self._live_session(slug).select_for_update().first()
            if live is not None:
                if live.messages.exists():
                    # Non-destructive: the current chat becomes a past chat.
                    live.is_archived = True
                    live.save(update_fields=["is_archived", "updated_at"])
                else:
                    # An empty chat has nothing worth keeping; drop it outright.
                    live.delete(soft=False)
            session = CopilotSession.objects.create(workspace=workspace, user=self.request.user)

        return Response(self._session_payload(session), status=status.HTTP_201_CREATED)


class CopilotSessionDetailEndpoint(CopilotSessionView):
    """One owned session: read it, rename/pin/archive/reopen it, or delete it.

    Every mutation is partial and independent: ``PATCH {is_archived}`` switches
    chats, ``PATCH {title}`` renames and ``PATCH {is_pinned}`` pins, in any
    combination. ``DELETE`` removes the chat for good (messages included, and its
    proposals are soft-deleted so the change history keeps its audit trail).
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def get(self, request, slug, session_id):
        session = self._owned_session(slug, session_id)
        if session is None:
            return Response({"error": "Session not found"}, status=status.HTTP_404_NOT_FOUND)
        return Response(self._session_payload(session), status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def patch(self, request, slug, session_id):
        session = self._owned_session(slug, session_id)
        if session is None:
            return Response({"error": "Session not found"}, status=status.HTTP_404_NOT_FOUND)

        has_archived = "is_archived" in request.data
        has_pinned = "is_pinned" in request.data
        has_title = "title" in request.data
        is_archived = request.data.get("is_archived")
        is_pinned = request.data.get("is_pinned")
        title = request.data.get("title")
        if has_archived and not isinstance(is_archived, bool):
            return Response({"error": "is_archived must be a boolean"}, status=status.HTTP_400_BAD_REQUEST)
        if has_pinned and not isinstance(is_pinned, bool):
            return Response({"error": "is_pinned must be a boolean"}, status=status.HTTP_400_BAD_REQUEST)
        if has_title and not isinstance(title, str):
            return Response({"error": "title must be a string"}, status=status.HTTP_400_BAD_REQUEST)
        if not (has_archived or has_pinned or has_title):
            return Response({"error": "Nothing to update"}, status=status.HTTP_400_BAD_REQUEST)

        if has_title:
            # The user's title wins over the auto-derived one. Clearing it (or
            # sending only spaces) reverts to the automatic title, never to
            # "Untitled", so a renamed chat can be un-renamed.
            session.custom_title = title.strip()[: self.TITLE_LENGTH]
        if has_pinned:
            session.is_pinned = is_pinned
        if has_archived:
            session.is_archived = is_archived

        # Only a field the request actually changed is written, so renaming
        # never rewrites the transcript and pinning never advances a version.
        changed = [
            field
            for field, requested in (
                ("custom_title", has_title),
                ("is_pinned", has_pinned),
                ("is_archived", has_archived),
            )
            if requested
        ]
        # Renaming or pinning is a change the user just made to this chat, so
        # the history may sort by it; an untouched title is never rewritten
        # from a stale copy the switch below read first.
        touch_activity = has_title or has_pinned

        if has_archived and not is_archived:
            # Reopen (switch): at most one active session per workspace, so the
            # current active must stop being active in the same transaction,
            # *before* this one becomes it — otherwise the one-live-session
            # constraint rejects the pair.
            with transaction.atomic():
                live = self._live_session(slug).select_for_update().exclude(pk=session.pk).first()
                if live is not None:
                    # Written as a queryset update, not a model save: Django
                    # collapses two saves of a row in one transaction into a
                    # single UPDATE that keeps only the last one's fields, which
                    # would leave both sessions active and trip the
                    # one-live-session constraint. Archiving is not activity, so
                    # ``updated_at`` is left alone and a switch never reorders
                    # the history.
                    CopilotSession.objects.filter(pk=live.pk).update(is_archived=True)
                session.is_archived = False
                # Reopening *is* this chat's latest activity, so it moves to the
                # top of history; the user's own title/pin ride along.
                session.save(update_fields=[*changed, "updated_at"])
        else:
            session.save(update_fields=[*changed, "updated_at"] if touch_activity else changed)
        return Response(self._session_payload(session), status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def delete(self, request, slug, session_id):
        """Delete a chat for good.

        The session and its messages go; its feedback and plans go with it. Its
        proposals are only *detached* (``session`` becomes null) — the change
        history reads them long after the chat they came from is gone, so their
        audit trail must survive the chat.
        """
        session = self._owned_session(slug, session_id)
        if session is None:
            return Response({"error": "Session not found"}, status=status.HTTP_404_NOT_FOUND)
        # A queryset delete (not ``session.delete()``): it removes exactly this
        # one row and lets the database cascade the messages, feedback and
        # plans, instead of walking them one by one.
        CopilotSession.objects.filter(pk=session.pk).delete(soft=False)
        return Response(status=status.HTTP_204_NO_CONTENT)


class CopilotSessionExportEndpoint(CopilotSessionView):
    """One owned chat as a plain, pasteable Markdown transcript.

    The whole conversation: every message, each tool call with its approval
    decision and the result the write returned, the read-tool lookups behind an
    answer, failed turns and trace ids. The panel copies it to the clipboard
    (or downloads it as ``.md``) so a user can hand a broken chat to another
    assistant, or to the people who maintain the copilot, without retyping it.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def get(self, request, slug, session_id):
        session = self._owned_session(slug, session_id)
        if session is None:
            return Response({"error": "Session not found"}, status=status.HTTP_404_NOT_FOUND)
        messages = list(session.messages.order_by("sequence", "created_at"))
        transcript = format_session_transcript(session, messages, proposals=self._proposal_map(session))
        filename = f"copilot-chat-{session.id}.md"
        response = HttpResponse(transcript, content_type="text/markdown; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        # The transcript is the user's own conversation: never cached anywhere
        # between the server and the browser.
        response["Cache-Control"] = "private, no-store"
        return response


class CopilotFeedbackSubmitEndpoint(BaseAPIView):
    """Record (or clear) a thumbs up/down on one assistant message.

    The panel sends the message's stable client id and the rating; the server
    resolves the message row (for its trace id and a content preview), then
    upserts one feedback row per (session, user, message). Sending the same
    rating again clears it, so a thumb is a toggle.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug):
        workspace = Workspace.objects.filter(slug=slug).first()
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        message_id = request.data.get("message_id")
        rating = request.data.get("rating")
        if not isinstance(message_id, str) or not message_id.strip():
            return Response({"error": "message_id is required"}, status=status.HTTP_400_BAD_REQUEST)
        if rating not in (CopilotFeedback.RATING_UP, CopilotFeedback.RATING_DOWN):
            return Response(
                {"error": f"rating must be '{CopilotFeedback.RATING_UP}' or '{CopilotFeedback.RATING_DOWN}'"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        note = request.data.get("note") or ""
        if not isinstance(note, str):
            note = ""
        note = note[:2000]

        session = self._feedback_session(workspace, request.data.get("session_id"))
        if session is None:
            return Response({"error": "Session not found"}, status=status.HTTP_404_NOT_FOUND)

        # The stable key is the client id, but attach the live message row when it
        # exists, for the trace id and a short preview on the admin list.
        message = session.messages.filter(client_id=message_id).order_by("sequence").first()
        existing = CopilotFeedback.objects.filter(
            session=session, user=request.user, client_message_id=message_id
        ).first()

        # The same rating again clears the thumb (toggle off).
        if existing is not None and existing.rating == rating:
            existing.delete(soft=False)
            return Response(
                {"id": None, "message_id": message_id, "rating": None, "session_id": str(session.id)},
                status=status.HTTP_200_OK,
            )

        fields = {
            "workspace": workspace,
            "message": message,
            "rating": rating,
            "note": note,
            "sequence": message.sequence if message else 0,
            "trace_id": message.trace_id if message else "",
            "message_preview": (message.content or "")[:160] if message else "",
        }
        if existing is not None:
            for key, value in fields.items():
                setattr(existing, key, value)
            existing.save()
            saved = existing
        else:
            saved = CopilotFeedback.objects.create(
                session=session, user=request.user, client_message_id=message_id, **fields
            )

        return Response(
            {
                "id": str(saved.id),
                "message_id": message_id,
                "rating": saved.rating,
                "note": saved.note,
                "session_id": str(session.id),
            },
            status=status.HTTP_201_CREATED,
        )

    def _feedback_session(self, workspace, session_id):
        """The session to attach feedback to, by explicit id or the active one."""
        user = self.request.user
        if isinstance(session_id, str) and session_id:
            try:
                return CopilotSession.objects.filter(
                    pk=session_id, user=user, workspace=workspace, deleted_at__isnull=True
                ).first()
            except (ValueError, TypeError):
                return None
        return CopilotSession.objects.filter(
            user=user, workspace=workspace, is_archived=False, deleted_at__isnull=True
        ).first()


class CopilotFeedbackListEndpoint(BaseAPIView):
    """Every copilot rating in a workspace, newest first, for workspace admins.

    This is the quality-measurement surface: admins see what answers users rated
    up or down, with the trace id linking each to the exact turn in Langfuse.
    """

    MAX_ROWS = 200

    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    def get(self, request, slug):
        workspace = Workspace.objects.filter(slug=slug).first()
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        rows = (
            CopilotFeedback.objects.filter(workspace=workspace)
            .select_related("user", "session")
            .order_by("-created_at")[: self.MAX_ROWS]
        )
        items = []
        for row in rows:
            email = row.user.email if row.user_id else ""
            items.append(
                {
                    "id": str(row.id),
                    "message_id": row.client_message_id,
                    "rating": row.rating,
                    "note": row.note,
                    "trace_id": row.trace_id,
                    "sequence": row.sequence,
                    "message_preview": row.message_preview,
                    "session_id": str(row.session_id) if row.session_id else None,
                    "created_at": row.created_at.isoformat(),
                    "user": {
                        "id": str(row.user_id),
                        "email": email,
                        "display_name": (row.user.display_name or email) if row.user_id else "",
                    },
                }
            )
        return Response({"feedback": items}, status=status.HTTP_200_OK)


def _proposal_project_id(proposal) -> str | None:
    """The project a proposal's write acted on, when its arguments name one.

    Writes carry the project through ``project_id`` in the arguments (or the
    edited arguments when the user changed them before approving). Workspace-level
    tools (members, webhooks, vault at the workspace root) have none.
    """
    for args in (proposal.edited_arguments, proposal.arguments):
        if isinstance(args, dict) and args.get("project_id"):
            return str(args["project_id"])
    return None


def _proposal_affected_count(proposal) -> int:
    """How many items a write touched, from its diff or arguments.

    The preview diff (card 23) already carries the resolved count for update
    tools; for a create the count is one, and for tools that name a scope of
    identifiers the count is the number of identifiers. Zero when unknown.
    """
    if isinstance(proposal.preview_diff, dict) and proposal.preview_diff.get("count"):
        return int(proposal.preview_diff["count"])
    for args in (proposal.edited_arguments, proposal.arguments):
        if not isinstance(args, dict):
            continue
        if isinstance(args.get("identifiers"), list):
            return len(args["identifiers"])
        if args.get("identifier") or args.get("project_id"):
            return 1
    return 0


def _proposal_history_row(proposal) -> dict:
    """One change-history row: who changed what, when, and how to undo it.

    The row is self-contained so the history screen renders it without further
    lookups: the acting user, the tool and its human summary, the plan (when the
    change was a step of a grouped job), the readable before/after diff, and the
    undo state. ``session_id``/``message_id`` let the screen open the originating
    conversation ("why did this happen"). Undo/redo go through the existing
    endpoints, keyed by ``id``.
    """
    args = proposal.edited_arguments or proposal.arguments or {}
    description = describe_action(proposal.user, proposal.workspace.slug, proposal.tool, args or {})
    return {
        "id": str(proposal.id),
        "tool": proposal.tool,
        "description": description,
        "source": proposal.source or "chat",
        "status": proposal.status,
        "affected_count": _proposal_affected_count(proposal),
        "project_id": _proposal_project_id(proposal),
        "preview_diff": proposal.preview_diff if isinstance(proposal.preview_diff, dict) else None,
        "plan_id": str(proposal.plan_id) if proposal.plan_id else None,
        "session_id": str(proposal.session_id) if proposal.session_id else None,
        "message_id": str(proposal.message_id) if proposal.message_id else None,
        "created_at": proposal.created_at.isoformat(),
        "decided_at": proposal.decided_at.isoformat() if proposal.decided_at else None,
        "undone_at": proposal.undone_at.isoformat() if proposal.undone_at else None,
        "user": {
            "id": str(proposal.user_id),
            "email": proposal.user.email if proposal.user_id else "",
            "display_name": (proposal.user.display_name or proposal.user.email) if proposal.user_id else "",
        },
    }


class CopilotChangeHistoryEndpoint(BaseAPIView):
    """The workspace's applied copilot changes, for review and undo.

    One place to see, explain and undo every change the copilot made: each row is
    an applied (or undone) proposal — who, when, which tool, what it touched, and
    whether it was later undone. Admins see the whole workspace; members see only
    their own changes. Filters narrow by user, project, tool, source (chat vs
    rule), undone state and date, and the list pages by ``page``/``page_size``.
    """

    DEFAULT_PAGE_SIZE = 50
    MAX_PAGE_SIZE = 200

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def get(self, request, slug):
        workspace = Workspace.objects.filter(slug=slug).first()
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        is_admin = WorkspaceMember.objects.filter(
            member=request.user, workspace=workspace, role=ROLE.ADMIN.value, is_active=True
        ).exists()

        # A member sees only their own changes; an admin sees the workspace's.
        queryset = CopilotProposal.objects.filter(workspace=workspace).select_related("user")
        if not is_admin:
            queryset = queryset.filter(user=request.user)

        # A change history row is an *applied* write (or a write that was applied
        # and later undone); pending/rejected/skipped/expired proposals are not
        # changes and never surface here.
        queryset = queryset.filter(status__in=[CopilotProposal.STATUS_APPLIED, CopilotProposal.STATUS_FAILED])

        # Filters.
        user_id = request.query_params.get("user")
        if user_id:
            # Admins may narrow to a member; members are already scoped to self,
            # so a mismatched ``user`` filter just returns nothing.
            queryset = queryset.filter(user_id=user_id)
        project_id = request.query_params.get("project")
        if project_id:
            # ``_proposal_project_id`` needs the arguments in memory; filter on
            # the JSON field instead so the query stays a database filter.
            queryset = queryset.filter(arguments__project_id=project_id) | queryset.filter(
                edited_arguments__project_id=project_id
            )
            queryset = queryset.distinct()
        tool = request.query_params.get("tool")
        if tool:
            queryset = queryset.filter(tool=tool)
        source = request.query_params.get("source")
        if source:
            queryset = queryset.filter(source=source)
        undone = request.query_params.get("undone")
        if undone is not None:
            if undone.lower() in ("true", "1", "yes"):
                queryset = queryset.filter(undone_at__isnull=False)
            elif undone.lower() in ("false", "0", "no"):
                queryset = queryset.filter(undone_at__isnull=True)
        after = request.query_params.get("after")
        if after:
            queryset = queryset.filter(created_at__gte=after)
        before = request.query_params.get("before")
        if before:
            queryset = queryset.filter(created_at__lte=before)

        try:
            page = max(int(request.query_params.get("page", 1)), 1)
        except (TypeError, ValueError):
            page = 1
        try:
            requested = int(request.query_params.get("page_size", self.DEFAULT_PAGE_SIZE))
            page_size = min(max(requested, 1), self.MAX_PAGE_SIZE)
        except (TypeError, ValueError):
            page_size = self.DEFAULT_PAGE_SIZE

        total = queryset.count()
        rows = queryset.order_by("-created_at")[(page - 1) * page_size : page * page_size]

        items = [_proposal_history_row(proposal) for proposal in rows]
        return Response(
            {
                "changes": items,
                "total": total,
                "page": page,
                "page_size": page_size,
                "has_more": page * page_size < total,
            },
            status=status.HTTP_200_OK,
        )
