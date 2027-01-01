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
from plane.app.permissions import (
    ROLE,
    ProjectPageCommentPermission,
    ProjectPagePermission,
    allow_permission,
    issue_hidden_from_guest,
)
from plane.app.serializers import PageCommentReactionSerializer, PageCommentSerializer
from plane.bgtasks.page_notification_task import page_comment_notifications, page_comment_resolved_notifications
from plane.db.models import (
    CopilotProposal,
    CopilotThreadRun,
    Issue,
    Notification,
    Page,
    PageComment,
    PageCommentReaction,
    ProjectMember,
)
from plane.utils.comment_mark_update import error_response_payload, resolve_mark_update
from plane.utils.comment_marks import (
    MarkTargetError,
    parse_mark_targets,
    strip_comment_mark_for_thread,
    stripped_text,
)
from plane.utils.host import base_host

# Local imports
from ..base import BaseAPIView, BaseViewSet
from ..issue.relation import issue_in_project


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


def _visible_issue_for_editing(request, slug, project_id, issue_id):
    """The work item, when the user may comment on its description.

    A restricted guest only sees issues they created (the same rule every
    issue sub-resource endpoint applies); a missing issue answers 404 so the
    API never confirms an issue in another project exists.
    """
    if not issue_in_project(issue_id, slug, project_id, include_archived=True):
        return None
    if issue_hidden_from_guest(request, slug, project_id, issue_id):
        return None
    return Issue.objects.filter(pk=issue_id, workspace__slug=slug, project_id=project_id).first()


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


def _live_thread_comments(target_filter, thread_id):
    """The live comments of one thread, earliest first (the first is its starter)."""
    comments = PageComment.objects.filter(**target_filter, deleted_at__isnull=True).order_by("created_at", "id")
    return [comment for comment in comments if thread_id in _thread_ids_of(comment)]


class _TargetCommentViewMixin:
    """Anchored comments and their threads, shared by pages and work item descriptions.

    The same contract on both surfaces: a comment is stored on its own row and
    is anchored to a quoted range (``anchor_kind="range"``) or a caret spot
    (``anchor_kind="spot"``), named by the ``thread_id`` written into the body
    as a comment mark. The only difference between a page and a work item
    description is how the target is resolved, who may edit it, and where the
    mark is written.
    """

    target_kind = "page"

    # -- target resolution (implemented per target) -------------------------
    def resolve_target(self, request, slug, project_id):
        """Return ``(target, error_response)`` for the URL target."""
        raise NotImplementedError

    def target_field(self):
        return "page" if self.target_kind == "page" else "issue"

    def target_filter(self, target):
        return {"page_id": target.id} if self.target_kind == "page" else {"issue_id": target.id}

    def target_create_kwargs(self, target):
        return {"page": target} if self.target_kind == "page" else {"issue": target}

    def target_content_html(self, target):
        return target.description_html or ""

    def target_not_found(self):
        return Response(
            {"error": "Page not found" if self.target_kind == "page" else "Issue not found"},
            status=status.HTTP_404_NOT_FOUND,
        )

    # -- rules (overridden where they differ) -------------------------------
    def locked_response(self, target):
        return None

    def can_modify(self, request, project_id, target, comment, action):
        """Whether the caller may edit (``action="edit"``) or remove a comment."""
        role = (
            ProjectMember.objects.filter(project_id=project_id, member=request.user, is_active=True)
            .values_list("role", flat=True)
            .first()
        )
        if comment.actor_id == request.user.id or role == ROLE.ADMIN.value:
            return True
        if self.target_kind == "page":
            return getattr(target, "owned_by_id", None) == request.user.id
        return False

    def notify(self, request, project_id, target, comment, thread_id, old_html=None, is_edit=False):
        """Page comments tell mentions/replies in the background; descriptions do not yet."""
        if self.target_kind != "page":
            return
        page_comment_notifications.delay(
            page_id=str(target.id),
            project_id=str(project_id),
            comment_id=str(comment.id),
            thread_id=str(thread_id) if thread_id else None,
            actor_id=str(request.user.id),
            comment_html=comment.comment_html,
            old_comment_html=old_html,
            is_edit=is_edit,
            origin=base_host(request=request, is_app=True),
        )

    def notify_resolved(self, request, project_id, target, thread_id):
        """Tell a page thread's participants it was resolved (in-app only)."""
        if self.target_kind != "page":
            return
        page_comment_resolved_notifications.delay(
            page_id=str(target.id),
            project_id=str(project_id),
            thread_id=str(thread_id) if thread_id else None,
            actor_id=str(request.user.id),
        )

    def trigger_copilot(self, request, project_id, target, comment, thread_id, old_html=None):
        """Queue the Copilot reply when a comment names ``@copilot`` in a thread.

        Only a new mention asks for a reply: an edit that keeps an existing
        mention, a bot-authored comment, and a comment with no thread to answer
        in are ignored. The task itself claims the mention idempotently (one
        reply per mention comment) and never starts a new thread.
        """
        if getattr(request.user, "is_bot", False) or not thread_id:
            return
        from plane.bgtasks.copilot_thread_task import copilot_thread_reply
        from plane.utils.copilot_thread import mention_text, mentions_copilot

        if not mentions_copilot(mention_text(comment)):
            return
        if old_html is not None:
            import re

            if mentions_copilot(re.sub(r"<[^>]+>", " ", old_html)):
                return
        copilot_thread_reply.delay(
            trigger_comment_id=str(comment.id),
            target_kind=self.target_kind,
            target_id=str(target.id),
            project_id=str(project_id),
            thread_id=str(thread_id),
            actor_id=str(request.user.id),
        )

    def place_marks(self, target, marks):
        """Write the anchors' wrappers into the stored body (idempotent)."""
        changed = False
        for mark in marks:
            result = resolve_mark_update(target.description_html, {"marks": [mark]})
            if not result.is_error and result.html is not None and result.html != target.description_html:
                target.description_html = result.html
                changed = True
        if changed:
            target.description_stripped = stripped_text(target.description_html) or None
            if self.target_kind == "page":
                target.save(update_fields=["description_html", "description_stripped", "updated_at"])
            else:
                target.save(update_fields=["description_html", "description_stripped", "updated_at"])

    def queryset_for_target(self, target):
        return (
            PageComment.objects.filter(**self.target_filter(target), deleted_at__isnull=True)
            .select_related("actor")
            .prefetch_related("reactions__actor")
        )

    # -- shared endpoints ---------------------------------------------------
    def list(self, request, slug, project_id, **kwargs):
        target, error = self.resolve_target(request, slug, project_id)
        if error is not None:
            return error
        comments = self.get_queryset().filter(**self.target_filter(target)).order_by("created_at")
        return Response(PageCommentSerializer(comments, many=True).data, status=status.HTTP_200_OK)

    def partial_update(self, request, slug, project_id, pk, **kwargs):
        """Edit a comment's body. The anchors and thread are never changed."""
        target, error = self.resolve_target(request, slug, project_id)
        if error is not None:
            return error
        locked = self.locked_response(target)
        if locked is not None:
            return locked

        comment = PageComment.objects.filter(id=pk, **self.target_filter(target), deleted_at__isnull=True).first()
        if comment is None:
            return Response({"error": "Comment not found"}, status=status.HTTP_404_NOT_FOUND)
        if comment.is_deleted:
            return Response({"error": "This comment has been deleted"}, status=status.HTTP_400_BAD_REQUEST)
        if not self.can_modify(request, project_id, target, comment, "edit"):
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

        self.notify(request, project_id, target, comment, comment.thread_id, old_html=old_html, is_edit=True)
        if comment.thread_id:
            self.trigger_copilot(request, project_id, target, comment, comment.thread_id, old_html=old_html)
        return Response(PageCommentSerializer(comment).data, status=status.HTTP_200_OK)

    def destroy(self, request, slug, project_id, pk, **kwargs):
        target, error = self.resolve_target(request, slug, project_id)
        if error is not None:
            return error
        locked = self.locked_response(target)
        if locked is not None:
            return locked

        comment = PageComment.objects.filter(id=pk, **self.target_filter(target), deleted_at__isnull=True).first()
        if comment is None:
            return Response({"error": "Comment not found"}, status=status.HTTP_404_NOT_FOUND)
        if not self.can_modify(request, project_id, target, comment, "delete"):
            return Response({"error": "You cannot remove this comment"}, status=status.HTTP_403_FORBIDDEN)

        if comment.is_deleted:
            return Response(status=status.HTTP_204_NO_CONTENT)

        # Deleting the starter of a thread that still has replies leaves a
        # tombstone in place ("comment deleted") so the thread keeps its
        # anchor and order; any other comment is simply removed.
        for thread_id in _thread_ids_of(comment):
            thread_comments = _live_thread_comments(self.target_filter(target), thread_id)
            if thread_comments and thread_comments[0].pk == comment.pk and len(thread_comments) > 1:
                comment.is_deleted = True
                comment.comment_html = ""
                comment.comment_stripped = ""
                comment.save(update_fields=["is_deleted", "comment_html", "comment_stripped", "updated_at"])
                return Response(PageCommentSerializer(comment).data, status=status.HTTP_200_OK)

        comment.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    def create(self, request, slug, project_id, **kwargs):
        target, error = self.resolve_target(request, slug, project_id)
        if error is not None:
            return error
        locked = self.locked_response(target)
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
                **self.target_filter(target), idempotency_key=idempotency_key, deleted_at__isnull=True
            ).first()
            if existing is not None:
                return Response(PageCommentSerializer(existing).data, status=status.HTTP_200_OK)

        # A comment may quote several ranges or carry spot anchors; accept a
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
                (mark_target,) = parse_mark_targets([payload])
            except MarkTargetError as error_msg:
                return Response({"anchors": [str(error_msg)]}, status=status.HTTP_400_BAD_REQUEST)
            if mark_target.kind == "spot" and mark_target.thread_id in seen_threads:
                return Response(
                    {"anchors": ["marks[].thread_id is repeated."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            seen_threads.add(mark_target.thread_id)
            if mark_target.kind == "spot":
                filter_kwargs = self.target_filter(target)
                existing = PageComment.objects.filter(
                    **filter_kwargs, thread_id=mark_target.thread_id, deleted_at__isnull=True
                )
                # A spot thread id is scoped to the document it belongs to: a
                # thread that exists on another page (or work item) must not be
                # silently re-created here as a new spot.
                elsewhere = PageComment.objects.filter(
                    thread_id=mark_target.thread_id, deleted_at__isnull=True
                ).exclude(**filter_kwargs)
                if elsewhere.exists() and not existing.exists():
                    return Response(
                        {"anchors": [f"Thread {mark_target.thread_id} belongs to another document."]},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if existing.exclude(anchor_kind="spot").exists():
                    return Response(
                        {"anchors": [f"Thread {mark_target.thread_id} is not a spot thread on this document."]},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                # A reply to an existing spot thread reuses its anchor (the
                # marker placement below is idempotent, so no second marker is
                # ever written for the same thread).
            targets.append(mark_target)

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
                    {"anchors": ["A comment needs an anchor (a quoted range or a caret spot)."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            thread_id = str(requested_thread_id)
            thread_comments = list(
                PageComment.objects.filter(
                    **self.target_filter(target), thread_id=thread_id, deleted_at__isnull=True
                ).order_by("created_at")
            )
            if not thread_comments:
                return Response(
                    {"thread_id": ["No thread with this id on this document."]},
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
                "kind": target_mark.kind,
                "thread_id": target_mark.thread_id,
                "quoted_text": target_mark.quoted_text,
                "prefix": target_mark.prefix,
                "suffix": target_mark.suffix,
                "resolved_at": None,
                "resolved_by": None,
            }
            for target_mark in targets[1:]
        ]

        serializer = PageCommentSerializer(
            data={
                "comment_html": request.data.get("comment_html", ""),
                "actor": request.user.id,
                **{self.target_field(): target.id},
            }
        )
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            try:
                comment = serializer.save(
                    **self.target_create_kwargs(target),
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
                # A concurrent double click won the unique target/key race: the
                # other request's comment is the answer, not a second comment.
                if not idempotency_key:
                    raise
                existing = PageComment.objects.filter(
                    **self.target_filter(target), idempotency_key=idempotency_key, deleted_at__isnull=True
                ).first()
                if existing is None:
                    raise
                return Response(PageCommentSerializer(existing).data, status=status.HTTP_200_OK)
            # A reply to an already-resolved thread inherits the resolve state,
            # so a late reply never silently reopens the thread.
            if thread_id:
                resolved_sibling = (
                    PageComment.objects.filter(
                        **self.target_filter(target), thread_id=thread_id, resolved_at__isnull=False
                    )
                    .order_by("resolved_at")
                    .first()
                )
                if resolved_sibling is not None:
                    comment.resolved_at = resolved_sibling.resolved_at
                    comment.resolved_by = resolved_sibling.resolved_by
                    comment.save(update_fields=["resolved_at", "resolved_by", "comment_stripped"])

        # Place the anchor's marker in the stored body so the thread is visible
        # even before a client writes it: a range wraps the quoted text in
        # <mark>, a spot drops a zero-width <comment-spot> at the gap between
        # prefix and suffix. This is idempotent, and a reply to an existing
        # thread reuses the root's anchor (no second marker).
        marks = [
            {
                "thread_id": target_mark.thread_id,
                "kind": target_mark.kind,
                "quoted_text": target_mark.quoted_text,
                "prefix": target_mark.prefix,
                "suffix": target_mark.suffix,
            }
            for target_mark in targets
        ]
        if marks:
            self.place_marks(target, marks)

        # Mentions and replies are told in the background, never in the request.
        self.notify(request, project_id, target, comment, thread_id)
        # An @copilot mention in the thread queues the Copilot's one reply.
        self.trigger_copilot(request, project_id, target, comment, thread_id)

        return Response(PageCommentSerializer(comment).data, status=status.HTTP_201_CREATED)

    # -- thread endpoints ---------------------------------------------------
    def _thread_resolve(self, request, slug, project_id, thread_id, resolved):
        target, error = self.resolve_target(request, slug, project_id)
        if error is not None:
            return error
        locked = self.locked_response(target)
        if locked is not None:
            return locked

        comments = list(PageComment.objects.filter(**self.target_filter(target), deleted_at__isnull=True))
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

        if resolved:
            self.notify_resolved(request, project_id, target, thread_id)

        return Response(PageCommentSerializer(matching, many=True).data, status=status.HTTP_200_OK)

    def _thread_delete(self, request, slug, project_id, thread_id):
        target, error = self.resolve_target(request, slug, project_id)
        if error is not None:
            return error
        locked = self.locked_response(target)
        if locked is not None:
            return locked

        thread_comments = _live_thread_comments(self.target_filter(target), thread_id)
        if not thread_comments:
            return Response({"error": "Thread not found"}, status=status.HTTP_404_NOT_FOUND)

        starter = thread_comments[0]
        if not self.can_modify(request, project_id, target, starter, "delete"):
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

            # A deleted thread leaves no mark or spot in the stored body: unwrap
            # its <mark> (keeping the quoted text) and drop its <comment-spot>.
            # The live collaborative Yjs document converges to the same state
            # when the client removes the local marker (see the frontend).
            new_html = strip_comment_mark_for_thread(target.description_html, thread_id)
            if new_html != (target.description_html or ""):
                target.description_html = new_html
                target.description_stripped = stripped_text(new_html) or None
                target.save(update_fields=["description_html", "description_stripped", "updated_at"])

        return Response(status=status.HTTP_204_NO_CONTENT)


class PageCommentViewSet(_TargetCommentViewMixin, BaseViewSet):
    """Comments on a page, plus their threads."""

    serializer_class = PageCommentSerializer
    model = PageComment
    permission_classes = [ProjectPageCommentPermission]
    target_kind = "page"

    def resolve_target(self, request, slug, project_id):
        page_id = self.kwargs.get("page_id")
        page = _visible_page_for_editing(request, slug, project_id, page_id)
        if page is None:
            return None, self.target_not_found()
        return page, None

    def locked_response(self, target):
        return _page_locked_response(target)

    def get_queryset(self):
        page_id = self.kwargs.get("page_id")
        # The page is already resolved inside its workspace and project by the
        # permission class and `_visible_page_for_editing`, so only its id is
        # needed here.
        return (
            PageComment.objects.filter(page_id=page_id, deleted_at__isnull=True)
            .select_related("actor")
            .prefetch_related("reactions__actor")
        )

    def list(self, request, slug, project_id, page_id):
        return super().list(request, slug, project_id, page_id=page_id)

    def partial_update(self, request, slug, project_id, page_id, pk):
        return super().partial_update(request, slug, project_id, pk=pk, page_id=page_id)

    def destroy(self, request, slug, project_id, page_id, pk):
        return super().destroy(request, slug, project_id, pk=pk, page_id=page_id)

    def create(self, request, slug, project_id, page_id):
        return super().create(request, slug, project_id, page_id=page_id)


class PageCommentReactionViewSet(BaseViewSet):
    """Emoji reactions on a page comment: list, add and remove the caller's own.

    Permission is the same as commenting on the page: anyone who can see a
    public page (including a project GUEST) may react, and a non-member gets no
    further than the page permission check. A reaction is keyed by the URL
    comment and must target a comment on the URL page.
    """

    serializer_class = PageCommentReactionSerializer
    model = PageCommentReaction
    permission_classes = [ProjectPageCommentPermission]

    def _comment(self, request, slug, project_id, page_id, comment_id):
        """The live comment on the URL page, plus the page it belongs to."""
        page = _visible_page_for_editing(request, slug, project_id, page_id)
        if page is None:
            return None, None, Response({"error": "Page not found"}, status=status.HTTP_404_NOT_FOUND)
        comment = PageComment.objects.filter(pk=comment_id, page=page, deleted_at__isnull=True).first()
        if comment is None:
            return None, None, Response({"error": "Comment not found"}, status=status.HTTP_404_NOT_FOUND)
        return page, comment, None

    def get_queryset(self):
        # A page is shared across every project it is linked to, so a reaction
        # follows the comment, not the project the page happened to be opened in.
        return (
            super()
            .get_queryset()
            .filter(workspace__slug=self.kwargs.get("slug"))
            .filter(comment_id=self.kwargs.get("pk"))
            .filter(comment__page_id=self.kwargs.get("page_id"))
            .select_related("actor")
            .order_by("-created_at")
        )

    def list(self, request, slug, project_id, page_id, pk):
        _, _, error = self._comment(request, slug, project_id, page_id, pk)
        if error is not None:
            return error
        reactions = self.get_queryset()
        return Response(PageCommentReactionSerializer(reactions, many=True).data, status=status.HTTP_200_OK)

    def create(self, request, slug, project_id, page_id, pk):
        page, comment, error = self._comment(request, slug, project_id, page_id, pk)
        if error is not None:
            return error
        locked = _page_locked_response(page)
        if locked is not None:
            return locked
        if comment.is_deleted:
            return Response({"error": "This comment has been deleted"}, status=status.HTTP_400_BAD_REQUEST)
        serializer = PageCommentReactionSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        try:
            with transaction.atomic():
                reaction = serializer.save(
                    project_id=project_id,
                    actor=request.user,
                    comment=comment,
                )
        except IntegrityError:
            return Response(
                {"error": "Reaction already exists for the user"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(PageCommentReactionSerializer(reaction).data, status=status.HTTP_201_CREATED)

    def destroy(self, request, slug, project_id, page_id, pk, reaction_code):
        page, comment, error = self._comment(request, slug, project_id, page_id, pk)
        if error is not None:
            return error
        locked = _page_locked_response(page)
        if locked is not None:
            return locked
        reaction = PageCommentReaction.objects.filter(
            workspace__slug=slug,
            comment=comment,
            reaction=reaction_code,
            actor=request.user,
        ).first()
        if reaction is None:
            return Response({"error": "Reaction not found"}, status=status.HTTP_404_NOT_FOUND)
        reaction.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class IssueDescriptionCommentViewSet(_TargetCommentViewMixin, BaseViewSet):
    """Comments on a work item description, using the same model as page comments."""

    serializer_class = PageCommentSerializer
    model = PageComment
    target_kind = "issue"

    def resolve_target(self, request, slug, project_id):
        issue_id = self.kwargs.get("issue_id")
        issue = _visible_issue_for_editing(request, slug, project_id, issue_id)
        if issue is None:
            return None, self.target_not_found()
        return issue, None

    def get_queryset(self):
        issue_id = self.kwargs.get("issue_id")
        return (
            PageComment.objects.filter(issue_id=issue_id, deleted_at__isnull=True)
            .select_related("actor")
            .prefetch_related("reactions__actor")
        )

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def list(self, request, slug, project_id, issue_id):
        return super().list(request, slug, project_id, issue_id=issue_id)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def partial_update(self, request, slug, project_id, issue_id, pk):
        return super().partial_update(request, slug, project_id, pk=pk, issue_id=issue_id)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def destroy(self, request, slug, project_id, issue_id, pk):
        return super().destroy(request, slug, project_id, pk=pk, issue_id=issue_id)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def create(self, request, slug, project_id, issue_id):
        return super().create(request, slug, project_id, issue_id=issue_id)


class PageCommentThreadResolveEndpoint(_TargetCommentViewMixin, BaseAPIView):
    """Resolve or reopen a page comment thread (every comment sharing ``thread_id``)."""

    permission_classes = [ProjectPageCommentPermission]
    target_kind = "page"

    def resolve_target(self, request, slug, project_id):
        page = _visible_page_for_editing(request, slug, project_id, self.kwargs.get("page_id"))
        if page is None:
            return None, self.target_not_found()
        return page, None

    def locked_response(self, target):
        return _page_locked_response(target)

    def post(self, request, slug, project_id, page_id, thread_id, action=None):
        # `action` is "resolve" or "reopen"; anything but an explicit reopen resolves.
        return self._thread_resolve(request, slug, project_id, thread_id, action != "reopen")


class IssueDescriptionCommentThreadResolveEndpoint(_TargetCommentViewMixin, BaseAPIView):
    """Resolve or reopen a work item description comment thread."""

    target_kind = "issue"

    def resolve_target(self, request, slug, project_id):
        issue = _visible_issue_for_editing(request, slug, project_id, self.kwargs.get("issue_id"))
        if issue is None:
            return None, self.target_not_found()
        return issue, None

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def post(self, request, slug, project_id, issue_id, thread_id, action=None):
        return self._thread_resolve(request, slug, project_id, thread_id, action != "reopen")


class PageCommentThreadDeleteEndpoint(_TargetCommentViewMixin, BaseAPIView):
    """Delete a whole page comment thread (its starter and page admins only)."""

    permission_classes = [ProjectPageCommentPermission]
    target_kind = "page"

    def resolve_target(self, request, slug, project_id):
        page = _visible_page_for_editing(request, slug, project_id, self.kwargs.get("page_id"))
        if page is None:
            return None, self.target_not_found()
        return page, None

    def locked_response(self, target):
        return _page_locked_response(target)

    def delete(self, request, slug, project_id, page_id, thread_id):
        return self._thread_delete(request, slug, project_id, thread_id)


class IssueDescriptionCommentThreadDeleteEndpoint(_TargetCommentViewMixin, BaseAPIView):
    """Delete a whole work item description comment thread."""

    target_kind = "issue"

    def resolve_target(self, request, slug, project_id):
        issue = _visible_issue_for_editing(request, slug, project_id, self.kwargs.get("issue_id"))
        if issue is None:
            return None, self.target_not_found()
        return issue, None

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def delete(self, request, slug, project_id, issue_id, thread_id):
        return self._thread_delete(request, slug, project_id, thread_id)


class PageCommentUnreadEndpoint(BaseAPIView):
    """The current user's unread comment threads on a page, and mark-read.

    Unread is derived from the in-app notifications the comment system creates:
    a thread is unread when the user has an unread ``page`` notification whose
    ``data.thread_id`` matches. ``GET`` returns the unread thread ids and the
    total unread count; ``POST`` marks every unread notification for the page
    (or one thread) read.
    """

    permission_classes = [ProjectPageCommentPermission]

    def _page(self, request, slug, project_id, page_id):
        return _visible_page_for_editing(request, slug, project_id, page_id)

    def get(self, request, slug, project_id, page_id):
        page = self._page(request, slug, project_id, page_id)
        if page is None:
            return Response({"error": "Page not found"}, status=status.HTTP_404_NOT_FOUND)

        unread = Notification.objects.filter(
            workspace__slug=slug,
            receiver_id=request.user.id,
            entity_name="page",
            entity_identifier=page.id,
            read_at__isnull=True,
            archived_at__isnull=True,
        )
        thread_ids = sorted(
            {str(row["data"].get("thread_id")) for row in unread.values("data") if row["data"].get("thread_id")}
        )
        return Response({"thread_ids": thread_ids, "count": unread.count()}, status=status.HTTP_200_OK)

    def post(self, request, slug, project_id, page_id):
        page = self._page(request, slug, project_id, page_id)
        if page is None:
            return Response({"error": "Page not found"}, status=status.HTTP_404_NOT_FOUND)

        thread_id = request.data.get("thread_id")
        unread = Notification.objects.filter(
            workspace__slug=slug,
            receiver_id=request.user.id,
            entity_name="page",
            entity_identifier=page.id,
            read_at__isnull=True,
        )
        if thread_id:
            unread = unread.filter(data__thread_id=str(thread_id))
        unread.update(read_at=timezone.now())
        return Response({"message": "Successful"}, status=status.HTTP_200_OK)


class _TargetCommentCopilotEndpoint(BaseAPIView):
    """The Copilot replies in a document's comment threads: read runs/cards, decide a card.

    A ``@copilot`` mention in a thread posts the bot's reply there (see
    ``copilot_thread_task``) and any change the model proposed during the run
    is returned here as cards with the proposal's server-side status. Deciding
    a card goes through the same locked ``decide_proposal`` path the chat
    resume uses: a card can run once, a double approve replays the stored
    result, and the approver's own permissions apply.
    """

    target_kind = "page"

    def resolve_target(self, request, slug, project_id):
        raise NotImplementedError

    def target_filter(self, target):
        return {"page_id": target.id} if self.target_kind == "page" else {"issue_id": target.id}

    def run_filter(self, target):
        key = "thread_run__page_id" if self.target_kind == "page" else "thread_run__issue_id"
        return {key: target.id}

    def _card_payload(self, request, slug, proposal):
        from plane.utils import ai_copilot

        arguments = proposal.arguments if isinstance(proposal.arguments, dict) else {}
        result = proposal.result if isinstance(proposal.result, dict) else {}
        undo_plan = proposal.undo_plan if isinstance(proposal.undo_plan, dict) else {}
        try:
            description = ai_copilot.describe_action(request.user, slug, proposal.tool, arguments)
        except Exception:  # noqa: BLE001 - a label must never break the card list
            description = proposal.tool
        return {
            "id": str(proposal.id),
            "tool": proposal.tool,
            "arguments": arguments,
            "description": description,
            "status": ai_copilot._CARD_STATUS_BY_PROPOSAL_STATUS.get(proposal.status, proposal.status),
            "preview_diff": proposal.preview_diff if isinstance(proposal.preview_diff, dict) else {},
            "result": result,
            "error": result.get("error") or "",
            "undoable": undo_plan.get("undoable") is True,
            "proposed_at": proposal.created_at.isoformat(),
            "expires_at": proposal.expires_at.isoformat(),
        }

    def get(self, request, slug, project_id, **kwargs):
        target, error = self.resolve_target(request, slug, project_id)
        if error is not None:
            return error
        runs = CopilotThreadRun.objects.filter(
            deleted_at__isnull=True, workspace_id=target.workspace_id, **self.target_filter(target)
        ).order_by("created_at")
        thread_id = request.query_params.get("thread_id")
        if thread_id:
            runs = runs.filter(thread_id=str(thread_id))
        payload = []
        for run in runs:
            proposals = CopilotProposal.objects.filter(thread_run=run, deleted_at__isnull=True).order_by("created_at")
            payload.append(
                {
                    "id": str(run.id),
                    "thread_id": run.thread_id,
                    "trigger_comment_id": str(run.trigger_comment_id) if run.trigger_comment_id else None,
                    "reply_comment_id": str(run.reply_comment_id) if run.reply_comment_id else None,
                    "status": run.status,
                    "error": run.error or "",
                    "created_at": run.created_at.isoformat(),
                    "cards": [self._card_payload(request, slug, proposal) for proposal in proposals],
                }
            )
        return Response({"runs": payload}, status=status.HTTP_200_OK)

    def post(self, request, slug, project_id, **kwargs):
        from plane.utils.ai_copilot import _CARD_STATUS_BY_PROPOSAL_STATUS, decide_proposal, disabled_tools_for

        target, error = self.resolve_target(request, slug, project_id)
        if error is not None:
            return error
        proposal_id = request.data.get("proposal_id")
        outcome = request.data.get("outcome")
        if not proposal_id or outcome not in ("approved", "rejected", "skipped"):
            return Response(
                {"error": "proposal_id and outcome ('approved', 'rejected' or 'skipped') are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        proposal = CopilotProposal.objects.filter(
            pk=proposal_id,
            workspace_id=target.workspace_id,
            deleted_at__isnull=True,
            thread_run__isnull=False,
            **self.run_filter(target),
        ).first()
        if proposal is None:
            return Response({"error": "Proposal not found on this document"}, status=status.HTTP_404_NOT_FOUND)

        workspace = target.workspace
        if outcome == "approved":
            ruling = {"approved": True}
        elif outcome == "rejected":
            ruling = {"rejected": True}
            note = request.data.get("note")
            if isinstance(note, str) and note.strip():
                ruling["note"] = note.strip()[:500]
        else:
            ruling = {"skipped": True}
        decided = decide_proposal(
            request.user,
            workspace,
            str(proposal.pk),
            ruling,
            disabled_tools_for(workspace),
            allow_thread=True,
        )
        return Response(
            {
                "id": str(proposal.pk),
                "status": _CARD_STATUS_BY_PROPOSAL_STATUS.get(decided.get("status"), decided.get("status")),
                "result": decided.get("result") or ruling.get("result") or {},
                "error": decided.get("error") or "",
                "undoable": decided.get("undoable") is True,
            },
            status=status.HTTP_200_OK,
        )


class PageCommentCopilotEndpoint(_TargetCommentCopilotEndpoint):
    """Copilot thread replies and approval cards on a page."""

    permission_classes = [ProjectPageCommentPermission]
    target_kind = "page"

    def resolve_target(self, request, slug, project_id):
        page = _visible_page_for_editing(request, slug, project_id, self.kwargs.get("page_id"))
        if page is None:
            return None, Response({"error": "Page not found"}, status=status.HTTP_404_NOT_FOUND)
        return page, None


class IssueDescriptionCommentCopilotEndpoint(_TargetCommentCopilotEndpoint):
    """Copilot thread replies and approval cards on a work item description."""

    target_kind = "issue"

    def resolve_target(self, request, slug, project_id):
        issue = _visible_issue_for_editing(request, slug, project_id, self.kwargs.get("issue_id"))
        if issue is None:
            return None, Response({"error": "Issue not found"}, status=status.HTTP_404_NOT_FOUND)
        return issue, None

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def get(self, request, slug, project_id, **kwargs):
        return super().get(request, slug, project_id, **kwargs)

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def post(self, request, slug, project_id, **kwargs):
        return super().post(request, slug, project_id, **kwargs)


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
