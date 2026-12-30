# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Page body mentions and page comment mentions/replies notify the right people.

Covers the rules from the card: one notification per new body mention (a
resave sends none), self mentions ignored, private-page non-owners skipped,
comment mentions and thread replies, the preference flag, and the unread/list
API including the mention filter.
"""

import uuid
from unittest import mock

import pytest
from rest_framework import status
from rest_framework.test import APIClient

from plane.bgtasks.page_notification_task import page_comment_notifications, page_comment_resolved_notifications
from plane.bgtasks.page_transaction_task import page_transaction
from plane.db.models import (
    EmailNotificationLog,
    Module,
    Notification,
    Page,
    PageComment,
    Project,
    ProjectMember,
    ProjectPage,
    User,
    UserFavorite,
    UserNotificationPreference,
    WorkspaceMember,
)

pytestmark = pytest.mark.unit


def _mention(user, transaction_id=None, entity_name="user_mention"):
    tx = f' id="{transaction_id}"' if transaction_id else ""
    return f'<mention-component{tx} entity_identifier="{user.id}" entity_name="{entity_name}"></mention-component>'


def _body(*mentions):
    return "<p>Hello " + " ".join(mentions) + " please review.</p>"


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Pages", identifier="PGS", workspace=workspace, created_by=create_user)
    ProjectMember.objects.create(project=project, member=create_user, workspace=workspace, role=20, is_active=True)
    return project


@pytest.fixture
def page(project, workspace, create_user):
    page = Page.objects.create(
        workspace=workspace,
        name="Release notes",
        owned_by=create_user,
        access=Page.PUBLIC_ACCESS,
        description_html="<p></p>",
    )
    ProjectPage.objects.create(workspace=workspace, project=project, page=page, created_by=create_user)
    return page


def _make_member(workspace, project, role=15, active=True, email=None):
    unique = uuid.uuid4().hex[:8]
    user = User.objects.create(
        email=email or f"member-{unique}@plane.so",
        username=f"member_{unique}",
        first_name="Mem",
        last_name="Ber",
    )
    if not active:
        user.is_active = False
        user.save(update_fields=["is_active"])
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=15)
    ProjectMember.objects.create(project=project, member=user, workspace=workspace, role=role, is_active=active)
    return user


def _run_page_transaction(page, new_html, old_html=None, actor=None):
    page_transaction(
        new_description_html=new_html,
        old_description_html=old_html,
        page_id=str(page.id),
        actor_id=str(actor.id) if actor else None,
    )


@pytest.mark.django_db
class TestBodyMentionNotifications:
    def test_body_mention_notifies_once_and_resave_does_not(self, workspace, project, page, create_user):
        member = _make_member(workspace, project)
        actor = create_user
        tx = str(uuid.uuid4())
        body = _body(_mention(member, tx))

        _run_page_transaction(page, body, old_html=None, actor=actor)
        assert Notification.objects.filter(receiver=member, entity_name="page", entity_identifier=page.id).count() == 1
        notification = Notification.objects.get(receiver=member, entity_identifier=page.id)
        assert notification.triggered_by_id == actor.id
        assert notification.project_id == project.id
        assert notification.workspace_id == page.workspace_id
        assert notification.data["type"] == "page_mention"
        assert notification.data["page_id"] == str(page.id)
        assert notification.data["name"] == page.name
        assert notification.data["project_id"] == str(project.id)
        assert member.display_name in notification.data["snippet"] or "Hello" in notification.data["snippet"]
        assert EmailNotificationLog.objects.filter(receiver=member, entity_identifier=page.id).count() == 1

        # Saving the exact same body again (same transaction id) must not notify again.
        _run_page_transaction(page, body, old_html=body, actor=actor)
        assert Notification.objects.filter(receiver=member, entity_identifier=page.id).count() == 1
        assert EmailNotificationLog.objects.filter(receiver=member, entity_identifier=page.id).count() == 1

    def test_self_mention_is_ignored(self, workspace, project, page, create_user):
        tx = str(uuid.uuid4())
        _run_page_transaction(page, _body(_mention(create_user, tx)), old_html=None, actor=create_user)
        assert Notification.objects.filter(receiver=create_user, entity_identifier=page.id).count() == 0
        assert EmailNotificationLog.objects.filter(receiver=create_user, entity_identifier=page.id).count() == 0

    def test_private_page_non_owner_is_skipped(self, workspace, project, page, create_user):
        page.access = Page.PRIVATE_ACCESS
        page.save(update_fields=["access"])
        other = _make_member(workspace, project)
        tx = str(uuid.uuid4())
        _run_page_transaction(page, _body(_mention(other, tx)), old_html=None, actor=create_user)
        assert not Notification.objects.filter(receiver=other, entity_identifier=page.id).exists()

        # The owner is still notified.
        owner_tx = str(uuid.uuid4())
        page.save(update_fields=["access"])
        # Owner mentions themselves? no: create a second public page? Instead verify owner can be notified
        # when someone else saves and mentions the owner.
        other_actor = _make_member(workspace, project)
        # Make a second private page owned by create_user; other_actor cannot see it -> owner gets notified.
        public_page = Page.objects.create(
            workspace=workspace,
            name="Public page",
            owned_by=create_user,
            access=Page.PUBLIC_ACCESS,
        )
        ProjectPage.objects.create(workspace=workspace, project=project, page=public_page, created_by=create_user)
        _run_page_transaction(public_page, _body(_mention(create_user, owner_tx)), old_html=None, actor=other_actor)
        assert Notification.objects.filter(receiver=create_user, entity_identifier=public_page.id).count() == 1

    def test_inactive_or_non_member_is_skipped(self, workspace, project, page, create_user):
        inactive = _make_member(workspace, project, active=False)
        non_member = User.objects.create(
            email=f"outsider-{uuid.uuid4().hex[:8]}@plane.so", username=f"outsider_{uuid.uuid4().hex[:8]}"
        )
        tx_a, tx_b = str(uuid.uuid4()), str(uuid.uuid4())
        _run_page_transaction(
            page,
            _body(_mention(inactive, tx_a), _mention(non_member, tx_b)),
            old_html=None,
            actor=create_user,
        )
        assert not Notification.objects.filter(entity_identifier=page.id).exists()

    def test_preference_off_keeps_in_app_but_skips_email(self, workspace, project, page, create_user):
        member = _make_member(workspace, project)
        preference = UserNotificationPreference.objects.get(user=member)
        preference.mention = False
        preference.save(update_fields=["mention"])
        tx = str(uuid.uuid4())
        _run_page_transaction(page, _body(_mention(member, tx)), old_html=None, actor=create_user)
        assert Notification.objects.filter(receiver=member, entity_identifier=page.id).exists()
        assert not EmailNotificationLog.objects.filter(receiver=member, entity_identifier=page.id).exists()

    def test_module_page_includes_module_id(self, workspace, project, page, create_user):
        member = _make_member(workspace, project)
        module = Module.objects.create(name="Mod", project=project, workspace=workspace, page=page)
        tx = str(uuid.uuid4())
        _run_page_transaction(page, _body(_mention(member, tx)), old_html=None, actor=create_user)
        notification = Notification.objects.get(receiver=member, entity_identifier=page.id)
        assert notification.data["module_id"] == str(module.id)


def _comment_notifications(page, project, comment, thread_id, actor, html, old_html=None, is_edit=False):
    page_comment_notifications(
        page_id=str(page.id),
        project_id=str(project.id),
        comment_id=str(comment.id),
        thread_id=str(thread_id) if thread_id else None,
        actor_id=str(actor.id),
        comment_html=html,
        old_comment_html=old_html,
        is_edit=is_edit,
    )


@pytest.mark.django_db
class TestCommentNotifications:
    def _comment(self, page, actor, html, thread_id=None):
        return PageComment.objects.create(
            page=page,
            actor=actor,
            comment_html=html,
            thread_id=thread_id or str(uuid.uuid4()),
            anchor_kind="range",
            quoted_text="Friday at noon",
        )

    def test_comment_mention_notifies_mentioned_user(self, workspace, project, page, create_user):
        mentioned = _make_member(workspace, project)
        comment = self._comment(page, create_user, f"<p>{_mention(mentioned)}</p>")
        _comment_notifications(page, project, comment, comment.thread_id, create_user, comment.comment_html)

        assert Notification.objects.filter(
            receiver=mentioned, entity_name="page", entity_identifier=page.id, data__type="page_comment_mention"
        ).exists()
        notification = Notification.objects.get(receiver=mentioned, entity_identifier=page.id)
        assert notification.data["thread_id"] == comment.thread_id
        assert notification.data["comment_id"] == str(comment.id)

    def test_new_thread_notifies_page_owner_but_not_author(self, workspace, project, page, create_user):
        commenter = _make_member(workspace, project)
        comment = self._comment(page, commenter, "<p>First thought</p>")
        _comment_notifications(page, project, comment, comment.thread_id, commenter, comment.comment_html)

        assert Notification.objects.filter(
            receiver=create_user, entity_identifier=page.id, data__type="page_comment"
        ).exists()
        assert not Notification.objects.filter(receiver=commenter, entity_identifier=page.id).exists()

    def test_reply_notifies_thread_participants_not_author(self, workspace, project, page, create_user):
        first = _make_member(workspace, project)
        second = _make_member(workspace, project)
        root = self._comment(page, first, "<p>root</p>")
        reply = self._comment(page, second, "<p>reply</p>", thread_id=root.thread_id)
        _comment_notifications(page, project, reply, root.thread_id, second, reply.comment_html)

        # The first commenter hears about the reply; the author does not.
        assert Notification.objects.filter(
            receiver=first, entity_identifier=page.id, data__type="page_comment"
        ).exists()
        assert not Notification.objects.filter(receiver=second, entity_identifier=page.id).exists()
        # The page owner (create_user) is not in the thread, so not notified on a reply.
        assert not Notification.objects.filter(receiver=create_user, entity_identifier=page.id).exists()

    def test_edit_only_notifies_newly_added_mentions(self, workspace, project, page, create_user):
        first = _make_member(workspace, project)
        second = _make_member(workspace, project)
        old_html = f"<p>{_mention(first)}</p>"
        comment = self._comment(page, create_user, old_html)
        new_html = f"<p>{_mention(first)} and {_mention(second)}</p>"
        comment.comment_html = new_html
        comment.save()
        _comment_notifications(page, project, comment, comment.thread_id, create_user, new_html, old_html, is_edit=True)

        assert Notification.objects.filter(receiver=second, entity_identifier=page.id).exists()
        assert not Notification.objects.filter(receiver=first, entity_identifier=page.id).exists()

    def test_comment_self_mention_is_ignored(self, workspace, project, page, create_user):
        comment = self._comment(page, create_user, f"<p>{_mention(create_user)}</p>")
        _comment_notifications(page, project, comment, comment.thread_id, create_user, comment.comment_html)
        assert not Notification.objects.filter(
            receiver=create_user, entity_identifier=page.id, data__type="page_comment_mention"
        ).exists()

    def test_comment_mention_on_private_page_skips_non_owner(self, workspace, project, page, create_user):
        page.access = Page.PRIVATE_ACCESS
        page.save(update_fields=["access"])
        other = _make_member(workspace, project)
        comment = self._comment(page, create_user, f"<p>{_mention(other)}</p>")
        _comment_notifications(page, project, comment, comment.thread_id, create_user, comment.comment_html)
        assert not Notification.objects.filter(receiver=other, entity_identifier=page.id).exists()

    def test_comment_notifications_send_no_email(self, workspace, project, page, create_user):
        first = _make_member(workspace, project)
        root = self._comment(page, create_user, "<p>root</p>")
        reply = self._comment(page, first, "<p>reply</p>", thread_id=root.thread_id)
        # Reply by `first` -> create_user authored root, so create_user is a
        # thread participant and gets the reply notification.
        _comment_notifications(page, project, reply, root.thread_id, first, reply.comment_html)
        assert Notification.objects.filter(receiver=create_user, entity_identifier=page.id).exists()
        # Comment notifications are in-app only: no email log is ever created.
        assert not EmailNotificationLog.objects.filter(receiver=create_user, entity_identifier=page.id).exists()

    def test_new_thread_notifies_followers(self, workspace, project, page, create_user):
        follower = _make_member(workspace, project)
        UserFavorite.objects.create(
            workspace=workspace,
            user=follower,
            entity_type="page",
            entity_identifier=page.id,
            name=page.name,
        )
        commenter = _make_member(workspace, project)
        comment = self._comment(page, commenter, "<p>First thought</p>")
        _comment_notifications(page, project, comment, comment.thread_id, commenter, comment.comment_html)

        # The follower hears about the new thread, alongside the owner.
        assert Notification.objects.filter(
            receiver=follower, entity_identifier=page.id, data__type="page_comment"
        ).exists()
        assert Notification.objects.filter(
            receiver=create_user, entity_identifier=page.id, data__type="page_comment"
        ).exists()

    def test_comment_notification_carries_the_quote(self, workspace, project, page, create_user):
        commenter = _make_member(workspace, project)
        comment = self._comment(page, commenter, "<p>First thought</p>")
        _comment_notifications(page, project, comment, comment.thread_id, commenter, comment.comment_html)
        notification = Notification.objects.get(receiver=create_user, entity_identifier=page.id)
        assert notification.data["snippet"] == "Friday at noon"
        assert notification.data["thread_id"] == comment.thread_id


@pytest.mark.django_db
class TestResolvedNotifications:
    def _comment(self, page, actor, html, thread_id=None):
        return PageComment.objects.create(
            page=page,
            actor=actor,
            comment_html=html,
            thread_id=thread_id or str(uuid.uuid4()),
            anchor_kind="range",
            quoted_text="Friday at noon",
        )

    def test_resolve_notifies_thread_participants_not_resolver(self, workspace, project, page, create_user):
        first = _make_member(workspace, project)
        second = _make_member(workspace, project)
        root = self._comment(page, first, "<p>root</p>")
        self._comment(page, second, "<p>reply</p>", thread_id=root.thread_id)

        # `second` resolves the thread; `first` (a participant) hears about it.
        page_comment_resolved_notifications(
            page_id=str(page.id),
            project_id=str(project.id),
            thread_id=root.thread_id,
            actor_id=str(second.id),
        )

        assert Notification.objects.filter(
            receiver=first, entity_identifier=page.id, data__type="page_comment_resolved"
        ).exists()
        assert not Notification.objects.filter(receiver=second, entity_identifier=page.id).exists()
        notification = Notification.objects.get(receiver=first, entity_identifier=page.id)
        assert notification.data["thread_id"] == root.thread_id
        assert notification.data["snippet"] == "Friday at noon"

    def test_resolve_sends_no_email(self, workspace, project, page, create_user):
        first = _make_member(workspace, project)
        root = self._comment(page, first, "<p>root</p>")
        page_comment_resolved_notifications(
            page_id=str(page.id),
            project_id=str(project.id),
            thread_id=root.thread_id,
            actor_id=str(create_user.id),
        )
        assert Notification.objects.filter(receiver=first, entity_identifier=page.id).exists()
        assert not EmailNotificationLog.objects.filter(receiver=first, entity_identifier=page.id).exists()


@pytest.mark.unit
@pytest.mark.django_db
class TestPageEmailHandling:
    def test_stack_email_notification_groups_page_logs_by_page(self, workspace, project, page, create_user):
        from plane.bgtasks.email_notification_task import stack_email_notification
        from plane.db.models import EmailNotificationLog

        member = _make_member(workspace, project)
        log = EmailNotificationLog.objects.create(
            triggered_by=create_user,
            receiver=member,
            entity_identifier=page.id,
            entity_name="page",
            entity="page",
            data={"page": {"id": str(page.id), "name": page.name}, "type": "page_mention"},
        )
        with mock.patch("plane.bgtasks.email_notification_task.send_email_notification.delay") as delay:
            stack_email_notification()
        sent = {call.kwargs["issue_id"]: call.kwargs["email_notification_ids"] for call in delay.call_args_list}
        assert sent == {page.id: [log.id]}
        log.refresh_from_db()
        assert log.processed_at is not None

    def test_page_payload_is_detected(self):
        from plane.bgtasks.email_notification_task import is_page_payload

        assert is_page_payload({"actor": [{"page": {"id": "p"}}]}) is True
        assert is_page_payload({"actor": [{"issue": {"id": "i"}}]}) is False


@pytest.mark.contract
@pytest.mark.django_db
class TestPageNotificationList:
    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def test_list_returns_page_notifications_and_mention_filter(self, workspace, project, page, create_user):
        member = _make_member(workspace, project)
        # In-app mention notification for a page.
        Notification.objects.create(
            workspace=workspace,
            project=project,
            sender="in_app:page_activities:mentioned",
            triggered_by=create_user,
            receiver=member,
            entity_identifier=page.id,
            entity_name="page",
            title="mentioned",
            data={"type": "page_mention", "page_id": str(page.id)},
        )
        Notification.objects.create(
            workspace=workspace,
            project=project,
            sender="in_app:page_activities:commented",
            triggered_by=create_user,
            receiver=member,
            entity_identifier=page.id,
            entity_name="page",
            title="commented",
            data={"type": "page_comment", "page_id": str(page.id)},
        )
        client = self._client(member)
        url = f"/api/workspaces/{workspace.slug}/users/notifications/"

        # The default (non-mention) inbox shows page comment notifications and
        # leaves mention notifications to the mention tab/filter.
        response = client.get(url)
        assert response.status_code == status.HTTP_200_OK, getattr(response, "data", None)
        rows = [row for row in response.data if row["entity_name"] == "page"]
        assert [row["data"]["type"] for row in rows] == ["page_comment"]
        assert rows[0]["is_mentioned_notification"] is False

        # The mention filter includes page mention notifications.
        response = client.get(url, {"mentioned": "true"})
        assert response.status_code == status.HTTP_200_OK
        rows = [row for row in response.data if row["entity_name"] == "page"]
        assert len(rows) == 1
        assert rows[0]["data"]["type"] == "page_mention"
        assert rows[0]["is_mentioned_notification"] is True


@pytest.mark.contract
@pytest.mark.django_db
class TestPageCommentUnreadEndpoint:
    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def _unread_url(self, workspace, project, page):
        return f"/api/workspaces/{workspace.slug}/projects/{project.id}/pages/{page.id}/comments/unread/"

    def test_unread_lists_threads_and_count_and_mark_read(self, workspace, project, page, create_user):
        member = _make_member(workspace, project)
        # Two unread comment notifications for the member, one per thread.
        Notification.objects.create(
            workspace=workspace,
            project=project,
            sender="in_app:page_activities:commented",
            triggered_by=create_user,
            receiver=member,
            entity_identifier=page.id,
            entity_name="page",
            title="commented",
            data={"type": "page_comment", "page_id": str(page.id), "thread_id": "t1"},
        )
        Notification.objects.create(
            workspace=workspace,
            project=project,
            sender="in_app:page_activities:commented",
            triggered_by=create_user,
            receiver=member,
            entity_identifier=page.id,
            entity_name="page",
            title="commented",
            data={"type": "page_comment", "page_id": str(page.id), "thread_id": "t2"},
        )

        client = self._client(member)
        response = client.get(self._unread_url(workspace, project, page))
        assert response.status_code == status.HTTP_200_OK, getattr(response, "data", None)
        assert sorted(response.data["thread_ids"]) == ["t1", "t2"]
        assert response.data["count"] == 2

        # Marking one thread read clears only that thread's notification.
        response = client.post(self._unread_url(workspace, project, page), {"thread_id": "t1"}, format="json")
        assert response.status_code == status.HTTP_200_OK
        response = client.get(self._unread_url(workspace, project, page))
        assert response.data["thread_ids"] == ["t2"]
        assert response.data["count"] == 1

    def test_unread_is_scoped_to_the_receiver(self, workspace, project, page, create_user):
        member = _make_member(workspace, project)
        other = _make_member(workspace, project)
        Notification.objects.create(
            workspace=workspace,
            project=project,
            sender="in_app:page_activities:commented",
            triggered_by=create_user,
            receiver=member,
            entity_identifier=page.id,
            entity_name="page",
            title="commented",
            data={"type": "page_comment", "page_id": str(page.id), "thread_id": "t1"},
        )
        # `other` has no unread notifications for this page.
        client = self._client(other)
        response = client.get(self._unread_url(workspace, project, page))
        assert response.status_code == status.HTTP_200_OK
        assert response.data["thread_ids"] == []
        assert response.data["count"] == 0


@pytest.mark.contract
@pytest.mark.django_db
class TestPageCommentNotificationEndpoint:
    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def test_comment_create_queues_mention_and_thread_reply_notifications(self, workspace, project, page, create_user):
        from plane.celery import app as celery_app

        first = _make_member(workspace, project)
        second = _make_member(workspace, project)
        url = f"/api/workspaces/{workspace.slug}/projects/{project.id}/pages/{page.id}/comments/"

        original = (celery_app.conf.task_always_eager, celery_app.conf.task_eager_propagates)
        celery_app.conf.task_always_eager, celery_app.conf.task_eager_propagates = True, False
        try:
            client = self._client(first)
            # A new thread that mentions `second` (explicit mention) and by
            # being a new thread notifies the page owner (create_user).
            created = client.post(
                url,
                {
                    "comment_html": f"<p>Hi {_mention(second)} take a look</p>",
                    "anchor": {"thread_id": str(uuid.uuid4()), "quoted_text": "Friday at noon"},
                },
                format="json",
            )
            assert created.status_code == status.HTTP_201_CREATED, getattr(created, "data", None)
            thread_id = created.data["thread_id"]

            assert Notification.objects.filter(
                receiver=second, entity_identifier=page.id, data__type="page_comment_mention"
            ).exists()
            assert Notification.objects.filter(
                receiver=create_user, entity_identifier=page.id, data__type="page_comment"
            ).exists()
            assert not Notification.objects.filter(receiver=first, entity_identifier=page.id).exists()

            # A reply notifies the other thread participant (first), not the reply author (second).
            client_second = self._client(second)
            reply = client_second.post(
                url,
                {"comment_html": "<p>on it</p>", "thread_id": thread_id},
                format="json",
            )
            assert reply.status_code == status.HTTP_201_CREATED, getattr(reply, "data", None)
            assert Notification.objects.filter(
                receiver=first, entity_identifier=page.id, data__type="page_comment"
            ).exists()
        finally:
            celery_app.conf.task_always_eager, celery_app.conf.task_eager_propagates = original
