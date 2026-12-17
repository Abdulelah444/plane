# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

# Third party imports
from rest_framework import status
from rest_framework.response import Response

# Module imports
from plane.app.permissions import ROLE, ProjectPagePermission
from plane.app.serializers import PageCommentSerializer
from plane.db.models import Page, PageComment, ProjectMember
from plane.utils.comment_mark_update import error_response_payload, resolve_mark_update
from plane.utils.comment_marks import MarkTargetError, parse_mark_targets, stripped_text

# Local imports
from ..base import BaseAPIView, BaseViewSet


def _visible_page_for_editing(request, slug, project_id, page_id):
    """The page, when the user may comment on it (the page PATCH permission).

    Mirrors ``PagesDescriptionViewSet``: the owner always, and anyone else only
    for a public page. A page that is not reachable this way answers 404 so the
    API never confirms a private page exists.
    """
    return (
        Page.objects.filter(
            Q(owned_by=request.user) | Q(access=Page.PUBLIC_ACCESS),
            pk=page_id,
            workspace__slug=slug,
            projects__id=project_id,
            project_pages__deleted_at__isnull=True,
        )
        .distinct()
        .first()
    )


def _page_locked_response(page):
    if page.is_locked:
        return Response({"error": "Page is locked"}, status=status.HTTP_400_BAD_REQUEST)
    return None


class PageCommentViewSet(BaseViewSet):
    """Comments on a page, plus their threads.

    A page comment is an ordinary comment body; when it is anchored it also
    names the ``thread_id`` written into the page body as a comment mark, and
    the quoted text it refers to. Threads group comments that share a
    ``thread_id``; resolve/reopen is thread-level and is written to every
    comment in the thread, the same rule work item anchors use.
    """

    serializer_class = PageCommentSerializer
    model = PageComment
    permission_classes = [ProjectPagePermission]

    def get_queryset(self):
        page_id = self.kwargs.get("page_id")
        # The page is already resolved inside its workspace and project by the
        # permission class and `_visible_page_for_editing`, so only its id is
        # needed here.
        return PageComment.objects.filter(page_id=page_id, deleted_at__isnull=True).select_related("actor")

    def list(self, request, slug, project_id, page_id):
        page = _visible_page_for_editing(request, slug, project_id, page_id)
        if page is None:
            return Response({"error": "Page not found"}, status=status.HTTP_404_NOT_FOUND)
        comments = self.get_queryset().filter(page_id=page.id).order_by("created_at")
        return Response(PageCommentSerializer(comments, many=True).data, status=status.HTTP_200_OK)

    def destroy(self, request, slug, project_id, page_id, pk):
        page = _visible_page_for_editing(request, slug, project_id, page_id)
        if page is None:
            return Response({"error": "Page not found"}, status=status.HTTP_404_NOT_FOUND)
        locked = _page_locked_response(page)
        if locked is not None:
            return locked

        comment = PageComment.objects.filter(id=pk, page_id=page.id, deleted_at__isnull=True).first()
        if comment is None:
            return Response({"error": "Comment not found"}, status=status.HTTP_404_NOT_FOUND)
        # The author, the page owner and an admin may remove a comment.
        role = ProjectMember.objects.filter(
            project_id=project_id, member=request.user, is_active=True
        ).values_list("role", flat=True).first()
        if comment.actor_id != request.user.id and page.owned_by_id != request.user.id and role != ROLE.ADMIN.value:
            return Response({"error": "You cannot remove this comment"}, status=status.HTTP_403_FORBIDDEN)

        comment.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    def create(self, request, slug, project_id, page_id):
        page = _visible_page_for_editing(request, slug, project_id, page_id)
        if page is None:
            return Response({"error": "Page not found"}, status=status.HTTP_404_NOT_FOUND)
        locked = _page_locked_response(page)
        if locked is not None:
            return locked

        anchor = request.data.get("anchor")
        thread_id = quoted_text = prefix = suffix = None
        if anchor is not None:
            if not isinstance(anchor, dict):
                return Response(
                    {"anchor": ["Expected an object with thread_id and quoted_text."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            try:
                target = parse_mark_targets([anchor])[0]
            except MarkTargetError as error:
                return Response({"anchor": [str(error)]}, status=status.HTTP_400_BAD_REQUEST)
            thread_id, quoted_text, prefix, suffix = (
                target.thread_id,
                target.quoted_text,
                target.prefix,
                target.suffix,
            )

        serializer = PageCommentSerializer(
            data={"comment_html": request.data.get("comment_html", ""), "page": page.id, "actor": request.user.id}
        )
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            comment = serializer.save(
                page=page,
                actor=request.user,
                created_by=request.user,
                updated_by=request.user,
                thread_id=thread_id,
                quoted_text=quoted_text or "",
                anchor_prefix=prefix or "",
                anchor_suffix=suffix or "",
            )
            # A reply to an already-resolved thread inherits the resolve state,
            # so a late reply never silently reopens the thread.
            if thread_id:
                resolved_sibling = (
                    PageComment.objects.filter(page_id=page.id, thread_id=thread_id, resolved_at__isnull=False)
                    .order_by("resolved_at")
                    .first()
                )
                if resolved_sibling is not None:
                    comment.resolved_at = resolved_sibling.resolved_at
                    comment.resolved_by = resolved_sibling.resolved_by
                    comment.save(update_fields=["resolved_at", "resolved_by", "comment_stripped"])

        return Response(PageCommentSerializer(comment).data, status=status.HTTP_201_CREATED)


class PageCommentThreadResolveEndpoint(BaseAPIView):
    """Resolve or reopen a page comment thread (every comment sharing ``thread_id``)."""

    permission_classes = [ProjectPagePermission]

    def _apply(self, request, slug, project_id, page_id, thread_id, resolved):
        page = _visible_page_for_editing(request, slug, project_id, page_id)
        if page is None:
            return Response({"error": "Page not found"}, status=status.HTTP_404_NOT_FOUND)
        locked = _page_locked_response(page)
        if locked is not None:
            return locked

        comments = PageComment.objects.filter(page_id=page.id, thread_id=thread_id, deleted_at__isnull=True)
        if not comments.exists():
            return Response({"error": "Thread not found"}, status=status.HTTP_404_NOT_FOUND)

        updated_at = timezone.now()
        comments.update(
            resolved_at=updated_at if resolved else None,
            resolved_by=request.user if (resolved and request.user.is_authenticated) else None,
            updated_at=updated_at,
        )
        comments = PageComment.objects.filter(page_id=page.id, thread_id=thread_id, deleted_at__isnull=True).order_by(
            "created_at"
        )
        return Response(PageCommentSerializer(comments, many=True).data, status=status.HTTP_200_OK)

    def post(self, request, slug, project_id, page_id, thread_id, action=None):
        # `action` is "resolve" or "reopen"; anything but an explicit reopen resolves.
        return self._apply(request, slug, project_id, page_id, thread_id, action != "reopen")


class PageCommentMarkEndpoint(BaseAPIView):
    """Insert or remove comment marks on a page body, without owning it.

    The page body is a Yjs document that the live server keeps up to date, so
    this endpoint never accepts a whole document: it reads the stored
    ``description_html`` mirror, inserts the wrappers named by ``marks`` into
    it, and saves that back. Ranges that cannot be found in the current body are
    reported as ``unplaced`` and the thread is still kept by the comment itself,
    where the thread list shows it greyed out ("the text this referred to was
    changed"). Repeating the same request is harmless: a range already carrying
    the thread id is left alone.
    """

    permission_classes = [ProjectPagePermission]

    def _update(self, request, slug, project_id, page_id):
        page = _visible_page_for_editing(request, slug, project_id, page_id)
        if page is None:
            return Response({"error": "Page not found"}, status=status.HTTP_404_NOT_FOUND)
        locked = _page_locked_response(page)
        if locked is not None:
            return locked

        # Only the whole-document shape is refused here by choice: the client
        # sends ranges only, and anything else would race the live server.
        if "description_html" in request.data and "marks" not in request.data:
            return Response(
                {
                    "error": (
                        "A page body is owned by the collaborative editor; send marks "
                        "(thread_id, quoted_text, prefix, suffix) instead of description_html."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        result = resolve_mark_update(page.description_html, request.data)
        if result.is_error:
            return Response(error_response_payload(result), status=status.HTTP_400_BAD_REQUEST)

        before = page.description_html or ""
        if result.html is not None and result.html != before:
            page.description_html = result.html
            page.description_stripped = stripped_text(result.html) or None
            # The binary column belongs to the live server; only the HTML mirror
            # and its stripped copy are written here.
            page.save(update_fields=["description_html", "description_stripped", "updated_at"])

        return Response(
            {
                "id": str(page.id),
                "description_html": page.description_html,
                "placed": result.placed,
                "unplaced": result.unplaced,
            },
            status=status.HTTP_200_OK,
        )

    def patch(self, request, slug, project_id, page_id):
        return self._update(request, slug, project_id, page_id)

    def post(self, request, slug, project_id, page_id):
        return self._update(request, slug, project_id, page_id)
