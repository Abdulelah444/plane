# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import httpx
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response

from plane.app.permissions import ROLE, allow_permission
from plane.app.serializers import ProjectAISettingsSerializer, UserAIProviderSerializer
from plane.db.models import Project, UserAIProvider
from plane.utils.exception_logger import log_exception

from .base import BaseAPIView


def _probe_endpoint(provider: UserAIProvider) -> bool | None:
    """Best-effort reachability check for a provider endpoint.

    Returns ``None`` when the check cannot be made (no key stored), so the UI
    can distinguish "not checked" from "unreachable".
    """
    from plane.license.utils.encryption import decrypt_data

    if not provider.api_key_encrypted:
        return None

    api_key = decrypt_data(provider.api_key_encrypted)
    if not api_key:
        return None

    try:
        response = httpx.get(
            f"{provider.base_url.rstrip('/')}/models",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=5.0,
        )
        return response.status_code < 400
    except Exception as e:
        log_exception(e)
        return False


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
            serializer = UserAIProviderSerializer(
                provider,
                context={"request": request, "endpoint_reachable": _probe_endpoint(provider)},
            )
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
        from plane.utils.ai_provider import has_any_provider

        return Response(
            {
                "is_ai_configured": has_any_provider(request.user),
                "provider_count": UserAIProvider.objects.filter(user=request.user).count(),
            },
            status=status.HTTP_200_OK,
        )
