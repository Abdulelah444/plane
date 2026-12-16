# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import json

# Django imports
from django.utils import timezone
from django.db.models import Exists
from django.core.serializers.json import DjangoJSONEncoder
from django.db import IntegrityError, transaction

# Third Party imports
from rest_framework.response import Response
from rest_framework import status

# Module imports
from .. import BaseAPIView, BaseViewSet
from plane.app.serializers import (
    CommentReactionSerializer,
    IssueCommentAnchorSerializer,
    IssueCommentSerializer,
)
from plane.app.permissions import allow_permission, issue_hidden_from_guest, ROLE
from plane.db.models import IssueComment, IssueCommentAnchor, ProjectMember, CommentReaction, Project, Issue
from plane.bgtasks.issue_activities_task import issue_activity
from plane.utils.comment_marks import normalize_without_comment_marks
from plane.utils.content_validator import validate_html_content
from plane.utils.host import base_host
from plane.bgtasks.webhook_task import model_activity
from .relation import issue_in_project

# Only the content and visibility are client-writable; actor, parent and the
# other relations are set by the server.
COMMENT_WRITABLE_FIELDS = ("comment_html", "comment_json", "access")


class IssueCommentViewSet(BaseViewSet):
    serializer_class = IssueCommentSerializer
    model = IssueComment
    webhook_event = "issue_comment"

    filterset_fields = ["issue__id", "workspace__id"]

    def get_queryset(self):
        return self.filter_queryset(
            super()
            .get_queryset()
            .filter(workspace__slug=self.kwargs.get("slug"))
            .filter(project_id=self.kwargs.get("project_id"))
            .filter(issue_id=self.kwargs.get("issue_id"), issue__project_id=self.kwargs.get("project_id"))
            .filter(
                project__project_projectmember__member=self.request.user,
                project__project_projectmember__is_active=True,
                project__archived_at__isnull=True,
            )
            .select_related("project")
            .select_related("workspace")
            .select_related("issue", "anchor")
            .annotate(
                is_member=Exists(
                    ProjectMember.objects.filter(
                        workspace__slug=self.kwargs.get("slug"),
                        project_id=self.kwargs.get("project_id"),
                        member_id=self.request.user.id,
                        is_active=True,
                    )
                )
            )
            .distinct()
        )

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def list(self, request, slug, project_id, issue_id):
        # Same as the history endpoint: the issue must belong to the URL workspace + project.
        if not issue_in_project(issue_id, slug, project_id, include_archived=True):
            return Response({"error": "Issue not found"}, status=status.HTTP_404_NOT_FOUND)
        # A restricted guest may only see the comments of issues they created,
        # mirroring the issue-detail visibility rule.
        if issue_hidden_from_guest(request, slug, project_id, issue_id):
            return Response(
                {"error": "You are not allowed to view this issue"},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().list(request, slug, project_id, issue_id)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def retrieve(self, request, slug, project_id, issue_id, pk):
        # A restricted guest may only see the comments of issues they created,
        # mirroring the issue-detail visibility rule.
        if issue_hidden_from_guest(request, slug, project_id, issue_id):
            return Response(
                {"error": "You are not allowed to view this issue"},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().retrieve(request, slug, project_id, issue_id, pk)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def create(self, request, slug, project_id, issue_id):
        project = Project.objects.get(pk=project_id)
        # SECURITY: bind the issue to the URL workspace + project. `allow_permission` only
        # checks that the caller is a member of `project_id`, never that `issue_id` lives in
        # it, so a bare pk lookup let any project member comment on an issue in another
        # project/workspace — and read that issue's full `issue_detail` back out of the 201
        # response.
        issue = Issue.objects.filter(pk=issue_id, workspace__slug=slug, project_id=project_id).first()
        if issue is None:
            return Response({"error": "Issue not found"}, status=status.HTTP_404_NOT_FOUND)
        if (
            ProjectMember.objects.filter(
                workspace__slug=slug,
                project_id=project_id,
                member=request.user,
                role=5,
                is_active=True,
            ).exists()
            and not project.guest_view_all_features
            and not issue.created_by == request.user
        ):
            return Response(
                {"error": "You are not allowed to comment on the issue"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        data = {key: request.data[key] for key in COMMENT_WRITABLE_FIELDS if key in request.data}
        anchor_data = request.data.get("anchor")
        anchor_serializer = None
        if anchor_data is not None:
            if not isinstance(anchor_data, dict):
                return Response(
                    {"anchor": ["Expected an object with thread_id and quoted_text."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            anchor_serializer = IssueCommentAnchorSerializer(data=anchor_data)
            if not anchor_serializer.is_valid():
                return Response({"anchor": anchor_serializer.errors}, status=status.HTTP_400_BAD_REQUEST)
        serializer = IssueCommentSerializer(data=data)
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    comment = serializer.save(project_id=project_id, issue_id=issue_id, actor=request.user)
                    if anchor_serializer is not None:
                        anchor = anchor_serializer.save(
                            comment=comment,
                            issue=issue,
                            project=project,
                            created_by=request.user if request.user.is_authenticated else None,
                            updated_by=request.user if request.user.is_authenticated else None,
                        )
                        # A reply to an already-resolved thread inherits the resolve
                        # state, so a late reply never silently reopens the thread.
                        if anchor.thread_id:
                            resolved_sibling = (
                                IssueCommentAnchor.objects.filter(
                                    issue_id=issue_id, thread_id=anchor.thread_id, resolved_at__isnull=False
                                )
                                .order_by("resolved_at")
                                .first()
                            )
                            if resolved_sibling is not None:
                                anchor.resolved_at = resolved_sibling.resolved_at
                                anchor.resolved_by = resolved_sibling.resolved_by
                                anchor.save(update_fields=["resolved_at", "resolved_by"])
            except IntegrityError:
                return Response(
                    {"anchor": ["This thread id is already in use."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            issue_activity.delay(
                type="comment.activity.created",
                requested_data=json.dumps(serializer.data, cls=DjangoJSONEncoder),
                actor_id=str(self.request.user.id),
                issue_id=str(self.kwargs.get("issue_id")),
                project_id=str(self.kwargs.get("project_id")),
                current_instance=None,
                epoch=int(timezone.now().timestamp()),
                notification=True,
                origin=base_host(request=request, is_app=True),
            )
            # Send the model activity
            model_activity.delay(
                model_name="issue_comment",
                model_id=str(serializer.data["id"]),
                requested_data=data,
                current_instance=None,
                actor_id=request.user.id,
                slug=slug,
                origin=base_host(request=request, is_app=True),
            )
            return Response(IssueCommentSerializer(comment).data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @allow_permission(allowed_roles=[ROLE.ADMIN], creator=True, model=IssueComment)
    def partial_update(self, request, slug, project_id, issue_id, pk):
        issue_comment = IssueComment.objects.get(
            workspace__slug=slug, project_id=project_id, issue_id=issue_id, issue__project_id=project_id, pk=pk
        )
        data = {key: request.data[key] for key in COMMENT_WRITABLE_FIELDS if key in request.data}
        requested_data = json.dumps(data, cls=DjangoJSONEncoder)
        current_instance = json.dumps(IssueCommentSerializer(issue_comment).data, cls=DjangoJSONEncoder)
        serializer = IssueCommentSerializer(issue_comment, data=data, partial=True)
        if serializer.is_valid():
            if "comment_html" in data and data["comment_html"] != issue_comment.comment_html:
                serializer.save(edited_at=timezone.now())
            else:
                serializer.save()
            issue_activity.delay(
                type="comment.activity.updated",
                requested_data=requested_data,
                actor_id=str(request.user.id),
                issue_id=str(issue_id),
                project_id=str(project_id),
                current_instance=current_instance,
                epoch=int(timezone.now().timestamp()),
                notification=True,
                origin=base_host(request=request, is_app=True),
            )
            # Send the model activity
            model_activity.delay(
                model_name="issue_comment",
                model_id=str(pk),
                requested_data=data,
                current_instance=current_instance,
                actor_id=request.user.id,
                slug=slug,
                origin=base_host(request=request, is_app=True),
            )
            return Response(serializer.data, status=status.HTTP_200_OK)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @allow_permission(allowed_roles=[ROLE.ADMIN], creator=True, model=IssueComment)
    def destroy(self, request, slug, project_id, issue_id, pk):
        issue_comment = IssueComment.objects.get(
            workspace__slug=slug, project_id=project_id, issue_id=issue_id, issue__project_id=project_id, pk=pk
        )
        current_instance = json.dumps(IssueCommentSerializer(issue_comment).data, cls=DjangoJSONEncoder)
        issue_comment.delete()
        issue_activity.delay(
            type="comment.activity.deleted",
            requested_data=json.dumps({"comment_id": str(pk)}),
            actor_id=str(request.user.id),
            issue_id=str(issue_id),
            project_id=str(project_id),
            current_instance=current_instance,
            epoch=int(timezone.now().timestamp()),
            notification=True,
            origin=base_host(request=request, is_app=True),
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class IssueDescriptionCommentMarkEndpoint(BaseAPIView):
    """Add or remove comment marks on a work item description.

    The caller sends the full ``description_html`` with its comment marks. The
    endpoint sanitizes it, removes every comment mark from both the incoming and
    the stored HTML, and rejects the request unless the remaining content is
    identical. It can therefore never change the description's content, only
    which ranges carry a comment thread id. Permission is the same as creating a
    comment (ADMIN, MEMBER or GUEST with access to the issue).
    """

    def _update(self, request, slug, project_id, issue_id):
        issue = Issue.objects.filter(pk=issue_id, workspace__slug=slug, project_id=project_id).first()
        if issue is None:
            return Response({"error": "Issue not found"}, status=status.HTTP_404_NOT_FOUND)
        if issue_hidden_from_guest(request, slug, project_id, issue_id):
            return Response(
                {"error": "You are not allowed to view this issue"},
                status=status.HTTP_403_FORBIDDEN,
            )

        raw_html = request.data.get("description_html")
        if not isinstance(raw_html, str):
            return Response(
                {"description_html": ["This field is required and must be a string."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        is_valid, error_msg, sanitized_html = validate_html_content(raw_html)
        if not is_valid:
            return Response(
                {"description_html": [error_msg or "HTML content is not valid"]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        incoming_html = sanitized_html or ""

        stored_html = issue.description_html or ""
        if stored_html:
            stored_valid, stored_error, sanitized_stored = validate_html_content(stored_html)
            if not stored_valid:
                return Response(
                    {"error": stored_error or "Stored description could not be validated"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            stored_html = sanitized_stored or ""

        if normalize_without_comment_marks(incoming_html) != normalize_without_comment_marks(stored_html):
            return Response(
                {
                    "error": (
                        "This endpoint only adds or removes comment marks; "
                        "it cannot change the description content."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if incoming_html != issue.description_html:
            issue.description_html = incoming_html
            issue.save(update_fields=["description_html"])

        return Response(
            {
                "id": str(issue.id),
                "description_html": issue.description_html,
                "description_stripped": issue.description_stripped,
            },
            status=status.HTTP_200_OK,
        )

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def patch(self, request, slug, project_id, issue_id):
        return self._update(request, slug, project_id, issue_id)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def post(self, request, slug, project_id, issue_id):
        return self._update(request, slug, project_id, issue_id)


class IssueCommentThreadResolveEndpoint(BaseAPIView):
    """Resolve or reopen a comment thread.

    A thread is the set of anchors sharing ``thread_id``. Resolving writes
    ``resolved_at``/``resolved_by`` to every anchor of the thread (so any comment
    in the thread reports the same state); reopening clears them. The description
    mark is left untouched — the client drops the highlight by styling resolved
    threads, keeping the quote locatable under the Resolved filter.
    """

    def _anchors(self, slug, project_id, issue_id, thread_id):
        issue = Issue.objects.filter(pk=issue_id, workspace__slug=slug, project_id=project_id).first()
        if issue is None:
            return None, Response({"error": "Issue not found"}, status=status.HTTP_404_NOT_FOUND)
        if issue_hidden_from_guest(self.request, slug, project_id, issue_id):
            return None, Response(
                {"error": "You are not allowed to view this issue"},
                status=status.HTTP_403_FORBIDDEN,
            )
        anchors = IssueCommentAnchor.objects.filter(issue_id=issue_id, thread_id=thread_id)
        if not anchors.exists():
            return None, Response({"error": "Thread not found"}, status=status.HTTP_404_NOT_FOUND)
        return anchors, None

    def _apply(self, request, slug, project_id, issue_id, thread_id, resolved):
        anchors, error = self._anchors(slug, project_id, issue_id, thread_id)
        if error is not None:
            return error
        updated_at = timezone.now()
        resolved_by = request.user if (resolved and request.user.is_authenticated) else None
        anchors.update(
            resolved_at=updated_at if resolved else None,
            resolved_by=resolved_by,
            updated_at=updated_at,
        )
        anchors = IssueCommentAnchor.objects.filter(issue_id=issue_id, thread_id=thread_id)
        return Response(IssueCommentAnchorSerializer(anchors, many=True).data, status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def post(self, request, slug, project_id, issue_id, thread_id, action=None):
        # `action` is "resolve" or "reopen"; anything but an explicit reopen resolves.
        return self._apply(request, slug, project_id, issue_id, thread_id, action != "reopen")


class CommentReactionViewSet(BaseViewSet):
    serializer_class = CommentReactionSerializer
    model = CommentReaction

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .filter(workspace__slug=self.kwargs.get("slug"))
            .filter(project_id=self.kwargs.get("project_id"))
            .filter(comment_id=self.kwargs.get("comment_id"))
            .filter(
                project__project_projectmember__member=self.request.user,
                project__project_projectmember__is_active=True,
                project__archived_at__isnull=True,
            )
            .order_by("-created_at")
            .distinct()
        )

    def _comment_issue_hidden_from_guest(self, request, slug, project_id, comment_id):
        # A restricted guest may only see or react to comments on issues they
        # created, mirroring the issue-detail visibility rule. Comment reactions
        # are keyed by comment_id, so resolve the parent issue first.
        issue_id = (
            IssueComment.objects.filter(pk=comment_id, workspace__slug=slug, project_id=project_id)
            .values_list("issue_id", flat=True)
            .first()
        )
        return bool(issue_id) and issue_hidden_from_guest(request, slug, project_id, issue_id)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def list(self, request, slug, project_id, comment_id):
        if self._comment_issue_hidden_from_guest(request, slug, project_id, comment_id):
            return Response(
                {"error": "You are not allowed to view this issue"},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().list(request, slug, project_id, comment_id)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def create(self, request, slug, project_id, comment_id):
        if self._comment_issue_hidden_from_guest(request, slug, project_id, comment_id):
            return Response(
                {"error": "You are not allowed to view this issue"},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            # The URL comment must belong to the URL workspace + project (404 otherwise).
            IssueComment.objects.get(pk=comment_id, workspace__slug=slug, project_id=project_id)
            serializer = CommentReactionSerializer(data=request.data)
            if serializer.is_valid():
                serializer.save(
                    project_id=project_id,
                    actor_id=request.user.id,
                    comment_id=comment_id,
                )
                issue_activity.delay(
                    type="comment_reaction.activity.created",
                    requested_data=json.dumps(request.data, cls=DjangoJSONEncoder),
                    actor_id=str(request.user.id),
                    issue_id=None,
                    project_id=str(project_id),
                    current_instance=None,
                    epoch=int(timezone.now().timestamp()),
                    notification=True,
                    origin=base_host(request=request, is_app=True),
                )
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except IntegrityError:
            return Response(
                {"error": "Reaction already exists for the user"},
                status=status.HTTP_400_BAD_REQUEST,
            )

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def destroy(self, request, slug, project_id, comment_id, reaction_code):
        if self._comment_issue_hidden_from_guest(request, slug, project_id, comment_id):
            return Response(
                {"error": "You are not allowed to view this issue"},
                status=status.HTTP_403_FORBIDDEN,
            )
        comment_reaction = CommentReaction.objects.get(
            workspace__slug=slug,
            project_id=project_id,
            comment_id=comment_id,
            reaction=reaction_code,
            actor=request.user,
        )
        issue_activity.delay(
            type="comment_reaction.activity.deleted",
            requested_data=None,
            actor_id=str(self.request.user.id),
            issue_id=None,
            project_id=str(self.kwargs.get("project_id", None)),
            current_instance=json.dumps(
                {
                    "reaction": str(reaction_code),
                    "identifier": str(comment_reaction.id),
                    "comment_id": str(comment_id),
                }
            ),
            epoch=int(timezone.now().timestamp()),
            notification=True,
            origin=base_host(request=request, is_app=True),
        )
        comment_reaction.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
