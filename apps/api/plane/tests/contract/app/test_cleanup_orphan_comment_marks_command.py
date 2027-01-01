# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The one-off cleanup that strips comment marks pointing at deleted threads.

* a page body (or work item description) whose mark/spot references a thread
  with no live comment is cleaned: the range mark is unwrapped (keeping its
  quoted text) and the spot dropped, and the row is backed up;
* a mark whose thread still exists is left alone;
* the command is idempotent — running it again changes nothing.
"""

from io import StringIO

import pytest
from django.core.management import call_command

from plane.db.models import Issue, Page, PageComment, Project, ProjectMember

BODY = (
    "<p>The release train ships every Friday at noon and rolls out to canary first.</p>"
    '<p><mark data-comment-thread-id="{orphan}">Friday at noon</mark> is the cut.</p>'
    '<comment-spot data-comment-thread-id="{orphan_spot}"></comment-spot>'
)


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Cleanup", identifier="CLN", workspace=workspace, created_by=create_user)
    ProjectMember.objects.create(project=project, member=create_user, workspace=workspace, role=20, is_active=True)
    return project


def _orphan_html(thread_id, spot_id):
    return BODY.format(orphan=thread_id, orphan_spot=spot_id)


@pytest.mark.contract
@pytest.mark.django_db
class TestCleanupOrphanCommentMarks:
    def test_strips_orphan_marks_and_backs_up_changed_rows(self, workspace, project, create_user):
        orphan = "11111111-1111-1111-1111-111111111111"
        orphan_spot = "22222222-2222-2222-2222-222222222222"
        # A page and an issue each carry an orphan mark; the quoted text stays.
        page = Page.objects.create(
            workspace=workspace,
            owned_by=create_user,
            access=Page.PUBLIC_ACCESS,
            name="Body",
            description_html=_orphan_html(orphan, orphan_spot),
        )
        issue = Issue.objects.create(workspace=workspace, project=project, name="Item", description_html=_orphan_html(orphan, orphan_spot))

        out = StringIO()
        call_command("cleanup_orphan_comment_marks", stdout=out)
        result = out.getvalue()

        page.refresh_from_db()
        issue.refresh_from_db()
        for target in (page, issue):
            assert f'data-comment-thread-id="{orphan}"' not in target.description_html
            assert "data-comment-thread-id" not in target.description_html
            assert "Friday at noon" in target.description_html
        assert "Cleaned 2 rows" in result
        assert "4 orphan marks" in result

    def test_keeps_a_mark_whose_thread_still_exists(self, workspace, project, create_user):
        live_id = "33333333-3333-3333-3333-333333333333"
        html = _orphan_html(live_id, "44444444-4444-4444-4444-444444444444")
        page = Page.objects.create(
            workspace=workspace, owned_by=create_user, access=Page.PUBLIC_ACCESS, name="Body", description_html=html
        )
        PageComment.objects.create(
            page=page,
            actor=create_user,
            created_by=create_user,
            updated_by=create_user,
            comment_html="<p>hi</p>",
            thread_id=live_id,
            anchor_kind="range",
        )

        call_command("cleanup_orphan_comment_marks", stdout=StringIO())

        page.refresh_from_db()
        assert f'data-comment-thread-id="{live_id}"' in page.description_html
        # Only the spot (still orphan) is dropped.
        assert 'data-comment-thread-id="44444444-4444-4444-4444-444444444444"' not in page.description_html

    def test_is_idempotent_and_dry_run_writes_nothing(self, workspace, project, create_user):
        orphan = "55555555-5555-5555-5555-555555555555"
        page = Page.objects.create(
            workspace=workspace,
            owned_by=create_user,
            access=Page.PUBLIC_ACCESS,
            name="Body",
            description_html=_orphan_html(orphan, "66666666-6666-6666-6666-666666666666"),
        )
        before = page.description_html

        call_command("cleanup_orphan_comment_marks", "--dry-run", stdout=StringIO())
        page.refresh_from_db()
        assert page.description_html == before  # dry run changes nothing

        call_command("cleanup_orphan_comment_marks", stdout=StringIO())
        page.refresh_from_db()
        cleaned = page.description_html
        assert cleaned != before

        # Second real run changes nothing (idempotent), so no fresh backup rows.
        out = StringIO()
        call_command("cleanup_orphan_comment_marks", stdout=out)
        assert "Cleaned 0 rows" in out.getvalue()
        page.refresh_from_db()
        assert page.description_html == cleaned
