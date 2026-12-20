# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Third party imports
from rest_framework import status
from rest_framework.response import Response

from plane.app.permissions import ROLE, allow_permission
from plane.db.models import Workspace
from plane.utils.ai_provider import AIProviderError, resolve_provider
from plane.utils.ai_summary import generate_day_summary
from plane.utils.exception_logger import log_exception

from ..base import BaseAPIView


class WorkspaceAISummaryEndpoint(BaseAPIView):
    """Generate a short, plain-text AI summary of the user's recent work.

    The summary is stateless: every request re-reads the user's current activity
    and asks the model afresh. Unlike the copilot it accepts the instance-level
    provider (per-user provider -> user default -> instance key), so a workspace
    on an instance provider still gets a summary. Members only, to keep guests
    from drawing on the shared instance key.
    """

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug):
        workspace = Workspace.objects.filter(slug=slug).first()
        if workspace is None:
            return Response({"error": "Workspace not found", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

        try:
            provider = resolve_provider(request.user, task="chat")
        except AIProviderError as e:
            return Response({"error": str(e), "code": e.code}, status=status.HTTP_400_BAD_REQUEST)

        try:
            summary = generate_day_summary(provider, request.user, workspace)
        except Exception as e:
            log_exception(e)
            return Response(
                {"error": "The summary could not be generated.", "code": "generation_failed"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        return Response({"summary": summary}, status=status.HTTP_200_OK)
