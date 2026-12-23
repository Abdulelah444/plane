# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The description-version cap and dedup rules.

Both numbers used to be literals (``row_num__gt=20`` in the cleanup tasks, a
``600`` in the version tasks). These tests pin the behaviour that replaced them:

* the cap and the window come from settings, and a workspace overrides the cap;
* identical consecutive saves are skipped, so they never spend a slot;
* the two version tasks obey the content dedup and the workspace cap.
"""

from datetime import timedelta

import pytest
from django.conf import settings
from django.test import override_settings
from django.utils import timezone

from plane.bgtasks.cleanup_task import (
    get_issue_description_versions_queryset,
    get_page_versions_queryset,
)
from plane.bgtasks.issue_description_version_task import issue_description_version_task
from plane.bgtasks.page_version_task import track_page_version
from plane.db.models import Issue, IssueDescriptionVersion, Page, PageVersion
from plane.utils.version_history import (
    VERSION_HISTORY_LIMIT_KEY,
    decide_version,
    dedup_window,
    history_limit,
    instance_dedup_window,
    instance_history_limit,
    is_content_change,
)
from plane.tests.factories import ProjectFactory, UserFactory, WorkspaceFactory


class _FakeWorkspace:
    """A stand-in with only the attribute the resolver reads."""

    def __init__(self, ai_settings):
        self.ai_settings = ai_settings


class _FakeVersion:
    def __init__(self, html, owned_by, saved_at=None):
        self.description_html = html
        self.owned_by_id = owned_by
        self.last_saved_at = saved_at or timezone.now()


@pytest.mark.unit
class TestSettingsResolution:
    def test_the_defaults_are_the_old_literals(self):
        # The values that were hardcoded before are unchanged for an instance
        # that sets nothing: 20 versions, a 600-second window.
        assert instance_history_limit() == 20
        assert instance_dedup_window() == 600

    @override_settings(VERSION_HISTORY_LIMIT=5, VERSION_DEDUP_WINDOW_SECONDS=90)
    def test_the_instance_values_win_over_the_default(self):
        assert instance_history_limit() == 5
        assert dedup_window() == 90

    @override_settings(VERSION_HISTORY_LIMIT=0, VERSION_DEDUP_WINDOW_SECONDS=-1)
    def test_a_nonsensical_setting_falls_back_to_the_default(self):
        # A zero cap would delete every version; a negative window selects a
        # future cutoff. Both are refused rather than honoured.
        assert instance_history_limit() == 20
        assert instance_dedup_window() == 600

    @override_settings(VERSION_HISTORY_LIMIT=20)
    def test_a_workspace_overrides_only_the_cap(self):
        workspace = _FakeWorkspace({VERSION_HISTORY_LIMIT_KEY: 3})
        assert history_limit(workspace) == 3
        # No workspace means the instance answer.
        assert history_limit(None) == 20

    def test_a_garbage_workspace_value_falls_back_to_the_instance(self):
        assert history_limit(_FakeWorkspace({VERSION_HISTORY_LIMIT_KEY: "lots"})) == instance_history_limit()
        assert history_limit(_FakeWorkspace({VERSION_HISTORY_LIMIT_KEY: True})) == instance_history_limit()
        assert history_limit(_FakeWorkspace({VERSION_HISTORY_LIMIT_KEY: 10_000})) == instance_history_limit()


@pytest.mark.unit
class TestContentDedup:
    def test_identical_html_is_not_a_change(self):
        assert is_content_change("<p>same</p>", "<p>same</p>") is False

    def test_empty_and_an_empty_paragraph_mean_the_same(self):
        assert is_content_change(None, "<p></p>") is False
        assert is_content_change("", None) is False

    def test_a_real_edit_is_a_change(self):
        assert is_content_change("<p>one</p>", "<p>two</p>") is True

    def test_an_identical_save_is_skipped_whoever_sends_it(self):
        # Even another author saving the same payload is a no-op.
        latest = _FakeVersion("<p>same</p>", owned_by="someone-else")
        assert decide_version(latest, "a-user", "<p>same</p>").action == "skip"

    def test_the_same_author_inside_the_window_updates(self):
        latest = _FakeVersion("<p>old</p>", owned_by="user-1")
        decision = decide_version(latest, "user-1", "<p>new</p>")
        assert decision.action == "update"
        assert decision.version is latest

    @override_settings(VERSION_DEDUP_WINDOW_SECONDS=30)
    def test_a_save_outside_the_window_creates(self):
        latest = _FakeVersion("<p>old</p>", owned_by="user-1", saved_at=timezone.now() - timedelta(seconds=31))
        assert decide_version(latest, "user-1", "<p>new</p>").action == "create"

    def test_a_different_author_creates(self):
        latest = _FakeVersion("<p>old</p>", owned_by="user-1")
        assert decide_version(latest, "user-2", "<p>new</p>").action == "create"

    def test_no_existing_version_creates(self):
        assert decide_version(None, "user-1", "<p>new</p>").action == "create"


def _issue(workspace, project, owner):
    return Issue.objects.create(name="An item", workspace=workspace, project=project, created_by=owner)


@pytest.mark.unit
@pytest.mark.django_db
class TestIssueDescriptionVersionTask:
    def _setup(self):
        workspace = WorkspaceFactory()
        project = ProjectFactory(workspace=workspace)
        user = UserFactory()
        return workspace, project, user, _issue(workspace, project, user)

    def _save(self, issue, user, html, is_creating=False):
        import json

        issue.refresh_from_db()
        issue_description_version_task(
            updated_issue=json.dumps({"description_html": html}),
            issue_id=str(issue.id),
            user_id=str(user.id),
            is_creating=is_creating,
        )

    def test_an_identical_descriptions_save_is_not_recorded(self):
        workspace, project, user, issue = self._setup()
        Issue.objects.filter(pk=issue.pk).update(description_html="<p>same</p>")

        # A no-op save: the latest version already holds this payload.
        IssueDescriptionVersion.objects.create(
            workspace=workspace,
            project=project,
            issue=issue,
            owned_by=user,
            description_html="<p>same</p>",
        )
        self._save(issue, user, "<p>same</p>", is_creating=True)

        assert IssueDescriptionVersion.objects.filter(issue=issue).count() == 1

    def test_a_real_edit_by_the_same_author_updates_the_window(self):
        workspace, project, user, issue = self._setup()
        Issue.objects.filter(pk=issue.pk).update(description_html="<p>first</p>")
        IssueDescriptionVersion.objects.create(
            workspace=workspace,
            project=project,
            issue=issue,
            owned_by=user,
            description_html="<p>first</p>",
        )

        Issue.objects.filter(pk=issue.pk).update(description_html="<p>second</p>")
        self._save(issue, user, "<p>first</p>")

        versions = list(IssueDescriptionVersion.objects.filter(issue=issue))
        assert len(versions) == 1
        assert versions[0].description_html == "<p>second</p>"

    @override_settings(VERSION_DEDUP_WINDOW_SECONDS=30)
    def test_a_save_after_the_window_is_a_new_version(self):
        workspace, project, user, issue = self._setup()
        old = IssueDescriptionVersion.objects.create(
            workspace=workspace,
            project=project,
            issue=issue,
            owned_by=user,
            description_html="<p>first</p>",
        )
        IssueDescriptionVersion.objects.filter(pk=old.pk).update(
            last_saved_at=timezone.now() - timedelta(seconds=31)
        )
        Issue.objects.filter(pk=issue.pk).update(description_html="<p>second</p>")

        self._save(issue, user, "<p>first</p>")

        assert IssueDescriptionVersion.objects.filter(issue=issue).count() == 2

    @override_settings(VERSION_HISTORY_LIMIT=3)
    def test_the_workspace_cap_trims_inline(self):
        workspace, project, user, issue = self._setup()
        for index in range(6):
            IssueDescriptionVersion.objects.create(
                workspace=workspace,
                project=project,
                issue=issue,
                owned_by=user,
                description_html=f"<p>v{index}</p>",
                last_saved_at=timezone.now() - timedelta(minutes=10 - index),
            )
        Issue.objects.filter(pk=issue.pk).update(description_html="<p>latest</p>")

        self._save(issue, user, "<p>v5</p>")

        # The trim keeps three, and the newest is the one just written.
        remaining = list(
            IssueDescriptionVersion.objects.filter(issue=issue).order_by("-last_saved_at")
        )
        assert len(remaining) == 3
        assert remaining[0].description_html == "<p>latest</p>"


@pytest.mark.unit
@pytest.mark.django_db
class TestPageVersionTask:
    def _setup(self):
        workspace = WorkspaceFactory()
        project = ProjectFactory(workspace=workspace)
        user = UserFactory()
        page = Page.objects.create(
            workspace=workspace, name="A page", owned_by=user, description_html="<p>first</p>"
        )
        return workspace, project, user, page

    def test_an_identical_page_save_is_not_recorded(self):
        workspace, project, user, page = self._setup()
        PageVersion.objects.create(
            workspace=workspace,
            page=page,
            owned_by=user,
            description_html="<p>first</p>",
        )

        import json

        track_page_version(str(page.id), json.dumps({"description_html": "<p>other</p>"}), str(user.id))

        # The stored page is "<p>first</p>" and so is the latest version: a no-op.
        assert PageVersion.objects.filter(page=page).count() == 1

    @override_settings(VERSION_HISTORY_LIMIT=2)
    def test_the_page_cap_trims_to_the_workspace_value(self):
        workspace, project, user, page = self._setup()
        for index in range(3):
            PageVersion.objects.create(
                workspace=workspace,
                page=page,
                owned_by=user,
                description_html=f"<p>v{index}</p>",
                last_saved_at=timezone.now() - timedelta(minutes=10 - index),
            )
        Page.objects.filter(pk=page.pk).update(description_html="<p>new</p>")

        import json

        track_page_version(str(page.id), json.dumps({"description_html": "<p>something else</p>"}), str(user.id))

        remaining = list(PageVersion.objects.filter(page=page).order_by("-last_saved_at"))
        assert len(remaining) == 2
        assert remaining[0].description_html == "<p>new</p>"


@pytest.mark.unit
@pytest.mark.django_db
class TestCleanupQuerysets:
    def test_the_cap_param_controls_what_is_selected(self):
        workspace = WorkspaceFactory()
        project = ProjectFactory(workspace=workspace)
        user = UserFactory()
        issue = _issue(workspace, project, user)
        for index in range(5):
            IssueDescriptionVersion.objects.create(
                workspace=workspace,
                project=project,
                issue=issue,
                owned_by=user,
                description_html=f"<p>v{index}</p>",
            )

        # Keeping two leaves three to delete.
        assert len(list(get_issue_description_versions_queryset(_FakeWorkspace({VERSION_HISTORY_LIMIT_KEY: 2})))) == 3
        # Keeping ten leaves none.
        assert len(list(get_issue_description_versions_queryset(_FakeWorkspace({VERSION_HISTORY_LIMIT_KEY: 10})))) == 0

    def test_page_versions_follow_the_same_cap(self):
        workspace = WorkspaceFactory()
        user = UserFactory()
        page = Page.objects.create(workspace=workspace, name="p", owned_by=user)
        for index in range(4):
            PageVersion.objects.create(
                workspace=workspace, page=page, owned_by=user, description_html=f"<p>{index}</p>"
            )

        assert len(list(get_page_versions_queryset(_FakeWorkspace({VERSION_HISTORY_LIMIT_KEY: 1})))) == 3
