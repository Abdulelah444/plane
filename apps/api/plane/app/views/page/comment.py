# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Django imports
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

# Third party imports
from rest_framework import status
from rest_framework.response import Response

# Module imports
from plane.app.permissions import ROLE, ProjectPageCommentPermission, ProjectPagePermission
from plane.app.serializers import PageCommentSerializer
from plane.bgtasks.page_notification_task import page_comment_notifications
from plane.db.models import Page, PageComment, ProjectMember
from plane.utils.comment_mark_update import error_response_payload, resolve_mark_update
from plane.utils.comment_marks import MarkTargetError, parse_mark_targets, stripped_text
from plane.utils.host import base_host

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


def _thread_ids_of(comment):
    """Every thread a comment belongs to: its primary thread and any extra anchors."""
    thread_ids = []
    if comment.thread_id:
        thread_ids.append(comment.thread_id)
    for extra in comment.extra_anchors or []:
        if isinstance(extra, dict) and extra.get("thread_id") and extra["thread_id"] not in thread_ids:
            thread_ids.append(extra["thread_id"])
    return thread_ids


def _live_thread_comments(page_id, thread_id):
    """The live comments of one thread, earliest first (the first is its starter)."""
    comments = PageComment.objects.filter(page_id=page_id, deleted_at__isnull=True).order_by("created_at", "id")
    return [comment for comment in comments if thread_id in _thread_ids_of(comment)]


class PageCommentViewSet(BaseViewSet):
    """Comments on a page, plus their threads.

    A page comment is one thing: an ordinary comment body anchored to the page
    body, either to a quoted range (``anchor_kind="range"``) or to a caret spot
    (``anchor_kind="spot"``), naming the ``thread_id`` written into the body as
    a comment mark. Threads group comments that share a ``thread_id``;
    resolve/reopen is thread-level and is written to every comment in the
    thread, the same rule work item anchors use.
    """

    serializer_class = PageCommentSerializer
    model = PageComment
    permission_classes = [ProjectPageCommentPermission]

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

    def partial_update(self, request, slug, project_id, page_id, pk):
        """Edit a comment's body. The anchors and thread are never changed."""
        page = _visible_page_for_editing(request, slug, project_id, page_id)
        if page is None:
            return Response({"error": "Page not found"}, status=status.HTTP_404_NOT_FOUND)
        locked = _page_locked_response(page)
        if locked is not None:
            return locked

        comment = PageComment.objects.filter(id=pk, page_id=page.id, deleted_at__isnull=True).first()
        if comment is None:
            return Response({"error": "Comment not found"}, status=status.HTTP_404_NOT_FOUND)
        if comment.is_deleted:
            return Response({"error": "This comment has been deleted"}, status=status.HTTP_400_BAD_REQUEST)
        # The author, the page owner and an admin may edit a comment.
        role = (
            ProjectMember.objects.filter(project_id=project_id, member=request.user, is_active=True)
            .values_list("role", flat=True)
            .first()
        )
        if comment.actor_id != request.user.id and page.owned_by_id != request.user.id and role != ROLE.ADMIN.value:
            return Response({"error": "You cannot edit this comment"}, status=status.HTTP_403_FORBIDDEN)

        if "comment_html" not in request.data:
            return Response({"comment_html": ["This field is required."]}, status=status.HTTP_400_BAD_REQUEST)

        serializer = PageCommentSerializer(comment, data={"comment_html": request.data["comment_html"]}, partial=True)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        new_html = serializer.validated_data.get("comment_html", comment.comment_html)
        old_html = comment.comment_html
        if new_html == old_html:
            return Response(PageCommentSerializer(comment).data, status=status.HTTP_200_OK)

        comment.comment_html = new_html
        comment.comment_stripped = stripped_text(new_html)
        comment.edited_at = timezone.now()
        comment.save(update_fields=["comment_html", "comment_stripped", "edited_at", "updated_at"])

        from django.conf import settings

        origin = getattr(settings, "APP_BASE_URL", None) or getattr(settings, "WEB_URL", None)
        page_comment_notifications.delay(
            page_id=str(page.id),
            project_id=str(project_id),
            comment_id=str(comment.id),
            thread_id=str(comment.thread_id) if comment.thread_id else None,
            actor_id=str(request.user.id),
            comment_html=new_html,
            old_comment_html=old_html,
            is_edit=True,
            origin=origin,
        )
        return Response(PageCommentSerializer(comment).data, status=status.HTTP_200_OK)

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
        role = (
            ProjectMember.objects.filter(project_id=project_id, member=request.user, is_active=True)
            .values_list("role", flat=True)
            .first()
        )
        if comment.actor_id != request.user.id and page.owned_by_id != request.user.id and role != ROLE.ADMIN.value:
            return Response({"error": "You cannot remove this comment"}, status=status.HTTP_403_FORBIDDEN)

        if comment.is_deleted:
            return Response(status=status.HTTP_204_NO_CONTENT)

        # Deleting the starter of a thread that still has replies leaves a
        # tombstone in place ("comment deleted") so the thread keeps its
        # anchor and order; any other comment is simply removed.
        for thread_id in _thread_ids_of(comment):
            thread_comments = _live_thread_comments(page.id, thread_id)
            if thread_comments and thread_comments[0].pk == comment.pk and len(thread_comments) > 1:
                comment.is_deleted = True
                comment.comment_html = ""
                comment.comment_stripped = ""
                comment.save(update_fields=["is_deleted", "comment_html", "comment_stripped", "updated_at"])
                return Response(PageCommentSerializer(comment).data, status=status.HTTP_200_OK)

        comment.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    def create(self, request, slug, project_id, page_id):
        page = _visible_page_for_editing(request, slug, project_id, page_id)
        if page is None:
            return Response({"error": "Page not found"}, status=status.HTTP_404_NOT_FOUND)
        locked = _page_locked_response(page)
        if locked is not None:
            return locked

        # Posting is idempotent: a double click or a retry sends the same
        # idempotency key and gets back the comment that already exists instead
        # of creating a second one.
        idempotency_key = request.data.get("idempotency_key") or request.headers.get("Idempotency-Key")
        if isinstance(idempotency_key, str):
            idempotency_key = idempotency_key.strip()[:128] or None
        else:
            idempotency_key = None
        if idempotency_key:
            existing = PageComment.objects.filter(
                page_id=page.id, idempotency_key=idempotency_key, deleted_at__isnull=True
            ).first()
            if existing is not None:
                return Response(PageCommentSerializer(existing).data, status=status.HTTP_200_OK)

        # A page comment may quote several ranges or carry spot anchors; accept a
        # list, and the legacy single `anchor` shape as a one-entry list.
        anchor_payloads = request.data.get("anchors")
        if anchor_payloads is None and request.data.get("anchor") is not None:
            anchor_payloads = [request.data.get("anchor")]
        if anchor_payloads is None:
            anchor_payloads = []
        if not isinstance(anchor_payloads, list):
            return Response(
                {"anchors": ["Expected a list of {thread_id, quoted_text} or {kind: 'spot'} objects."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        targets = []
        seen_threads = set()
        for payload in anchor_payloads:
            if not isinstance(payload, dict):
                return Response(
                    {"anchors": ["Expected each anchor to be an object with thread_id and quoted_text."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            try:
                (target,) = parse_mark_targets([payload])
            except MarkTargetError as error:
                return Response({"anchors": [str(error)]}, status=status.HTTP_400_BAD_REQUEST)
            if target.kind == "spot" and target.thread_id in seen_threads:
                return Response(
                    {"anchors": ["marks[].thread_id is repeated."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            seen_threads.add(target.thread_id)
            if target.kind == "spot":
                existing = PageComment.objects.filter(
                    page_id=page.id, thread_id=target.thread_id, deleted_at__isnull=True
                )
                # A spot thread id is scoped to the page it belongs to: a thread
                # that exists on another page (but not on this one) must not be
                # silently re-created here as a new spot.
                elsewhere = PageComment.objects.filter(thread_id=target.thread_id, deleted_at__isnull=True).exclude(
                    page_id=page.id
                )
                if elsewhere.exists() and not existing.exists():
                    return Response(
                        {"anchors": [f"Thread {target.thread_id} belongs to another page."]},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if existing.exclude(anchor_kind="spot").exists():
                    return Response(
                        {"anchors": [f"Thread {target.thread_id} is not a spot thread on this page."]},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                # A reply to an existing spot thread reuses its anchor (the
                # marker placement below is idempotent, so no second marker is
                # ever written for the same thread).
            targets.append(target)

        # The first anchor lives in the flat fields (single-anchor fast path);
        # any further anchors go in `extra_anchors`.
        first = targets[0] if targets else None
        thread_id = None
        if first is not None:
            thread_id = first.thread_id
        else:
            # No anchor payload: a reply to an existing range/spot thread
            # (`{"thread_id": ...}` with no anchor). Every thread is a range
            # or a spot now — a brand-new unanchored thread (the legacy general
            # kind) is refused.
            requested_thread_id = request.data.get("thread_id")
            if not requested_thread_id:
                return Response(
                    {"anchors": ["A page comment needs an anchor (a quoted range or a caret spot)."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            thread_id = str(requested_thread_id)
            thread_comments = list(
                PageComment.objects.filter(page_id=page.id, thread_id=thread_id, deleted_at__isnull=True).order_by(
                    "created_at"
                )
            )
            if not thread_comments:
                return Response(
                    {"thread_id": ["No thread with this id on this page."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        anchor_kind = first.kind if first else None
        quoted_text = first.quoted_text if first else ""
        prefix = first.prefix if first else ""
        suffix = first.suffix if first else ""
        if first is None:
            # A reply reuses the thread root's anchor (a range or a spot).
            root = thread_comments[0]
            anchor_kind = root.anchor_kind
            quoted_text = root.quoted_text or ""
            prefix = root.anchor_prefix
            suffix = root.anchor_suffix
        extra_anchors = [
            {
                "kind": target.kind,
                "thread_id": target.thread_id,
                "quoted_text": target.quoted_text,
                "prefix": target.prefix,
                "suffix": target.suffix,
                "resolved_at": None,
                "resolved_by": None,
            }
            for target in targets[1:]
        ]

        serializer = PageCommentSerializer(
            data={"comment_html": request.data.get("comment_html", ""), "page": page.id, "actor": request.user.id}
        )
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            try:
                comment = serializer.save(
                    page=page,
                    actor=request.user,
                    created_by=request.user,
                    updated_by=request.user,
                    thread_id=thread_id,
                    anchor_kind=anchor_kind,
                    quoted_text=quoted_text or "",
                    anchor_prefix=prefix or "",
                    anchor_suffix=suffix or "",
                    extra_anchors=extra_anchors,
                    idempotency_key=idempotency_key,
                )
            except IntegrityError:
                # A concurrent double click won the unique (page, key) race: the
                # other request's comment is the answer, not a second comment.
                if not idempotency_key:
                    raise
                existing = PageComment.objects.filter(
                    page_id=page.id, idempotency_key=idempotency_key, deleted_at__isnull=True
                ).first()
                if existing is None:
                    raise
                return Response(PageCommentSerializer(existing).data, status=status.HTTP_200_OK)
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

        # Place the anchor's marker in the stored body so the thread is visible
        # even before the collaborative client writes it: a range wraps the
        # quoted text in <mark>, a spot drops a zero-width <comment-spot> at
        # the gap between prefix and suffix. This is idempotent, and a reply
        # to an existing thread reuses the root's anchor (no second marker).
        for target in targets:
            mark = {
                "thread_id": target.thread_id,
                "kind": target.kind,
                "quoted_text": target.quoted_text,
                "prefix": target.prefix,
                "suffix": target.suffix,
            }
            result = resolve_mark_update(page.description_html, {"marks": [mark]})
            if not result.is_error and result.html is not None and result.html != page.description_html:
                page.description_html = result.html
                page.description_stripped = stripped_text(result.html) or None
                page.save(update_fields=["description_html", "description_stripped", "updated_at"])

        # Mentions and replies are told in the background, never in the request.
        page_comment_notifications.delay(
            page_id=str(page.id),
            project_id=str(project_id),
            comment_id=str(comment.id),
            thread_id=str(thread_id) if thread_id else None,
            actor_id=str(request.user.id),
            comment_html=comment.comment_html,
            old_comment_html=None,
            is_edit=False,
            origin=base_host(request=request, is_app=True),
        )

        return Response(PageCommentSerializer(comment).data, status=status.HTTP_201_CREATED)


class PageCommentThreadResolveEndpoint(BaseAPIView):
    """Resolve or reopen a page comment thread (every comment sharing ``thread_id``)."""

    permission_classes = [ProjectPageCommentPermission]

    def _apply(self, request, slug, project_id, page_id, thread_id, resolved):
        page = _visible_page_for_editing(request, slug, project_id, page_id)
        if page is None:
            return Response({"error": "Page not found"}, status=status.HTTP_404_NOT_FOUND)
        locked = _page_locked_response(page)
        if locked is not None:
            return locked

        comments = list(PageComment.objects.filter(page_id=page.id, deleted_at__isnull=True))
        updated_at = timezone.now()
        resolved_by_id = request.user.id if (resolved and request.user.is_authenticated) else None

        matching = []
        for comment in comments:
            is_primary = bool(comment.thread_id) and comment.thread_id == thread_id
            extra_index = None
            if not is_primary:
                for index, extra in enumerate(comment.extra_anchors or []):
                    if isinstance(extra, dict) and extra.get("thread_id") == thread_id:
                        extra_index = index
                        break
            if not is_primary and extra_index is None:
                continue

            if is_primary:
                comment.resolved_at = updated_at if resolved else None
                comment.resolved_by_id = resolved_by_id
                comment.updated_at = updated_at
                comment.save(update_fields=["resolved_at", "resolved_by", "updated_at"])
            else:
                extras = list(comment.extra_anchors or [])
                extras[extra_index] = {
                    **extras[extra_index],
                    "resolved_at": updated_at.isoformat() if resolved else None,
                    "resolved_by": str(resolved_by_id) if resolved_by_id else None,
                }
                comment.extra_anchors = extras
                comment.updated_at = updated_at
                comment.save(update_fields=["extra_anchors", "updated_at"])
            matching.append(comment)

        if not matching:
            return Response({"error": "Thread not found"}, status=status.HTTP_404_NOT_FOUND)

        return Response(PageCommentSerializer(matching, many=True).data, status=status.HTTP_200_OK)

    def post(self, request, slug, project_id, page_id, thread_id, action=None):
        # `action` is "resolve" or "reopen"; anything but an explicit reopen resolves.
        return self._apply(request, slug, project_id, page_id, thread_id, action != "reopen")


class PageCommentThreadDeleteEndpoint(BaseAPIView):
    """Delete a whole page comment thread (its starter and page admins only)."""

    permission_classes = [ProjectPageCommentPermission]

    def delete(self, request, slug, project_id, page_id, thread_id):
        page = _visible_page_for_editing(request, slug, project_id, page_id)
        if page is None:
            return Response({"error": "Page not found"}, status=status.HTTP_404_NOT_FOUND)
        locked = _page_locked_response(page)
        if locked is not None:
            return locked

        thread_comments = _live_thread_comments(page.id, thread_id)
        if not thread_comments:
            return Response({"error": "Thread not found"}, status=status.HTTP_404_NOT_FOUND)

        role = (
            ProjectMember.objects.filter(project_id=project_id, member=request.user, is_active=True)
            .values_list("role", flat=True)
            .first()
        )
        starter = thread_comments[0]
        if starter.actor_id != request.user.id and page.owned_by_id != request.user.id and role != ROLE.ADMIN.value:
            return Response({"error": "You cannot delete this thread"}, status=status.HTTP_403_FORBIDDEN)

        with transaction.atomic():
            for comment in thread_comments:
                if comment.thread_id == thread_id:
                    comment.delete()
                    continue
                # The thread is an extra anchor on a comment that also belongs
                # to another thread: drop just this anchor, keep the comment.
                extras = [
                    extra
                    for extra in (comment.extra_anchors or [])
                    if not (isinstance(extra, dict) and extra.get("thread_id") == thread_id)
                ]
                comment.extra_anchors = extras
                comment.save(update_fields=["extra_anchors", "updated_at"])

        return Response(status=status.HTTP_204_NO_CONTENT)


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
