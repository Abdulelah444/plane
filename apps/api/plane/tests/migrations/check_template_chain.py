# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Migration-chain check for the data-hint strip + section-key constraint.

Drives MigrationExecutor against a scratch database ``plane_chain_check``:

1. migrate to 0132,
2. seed a 10-section template (two shared headings, one empty heading) plus
   work items, a page, a draft and a comment carrying old ``data-hint`` markup —
   including one soft-deleted work item,
3. migrate forward to the latest,
4. assert keys are unique/non-empty and every ``data-hint`` is stripped,
   including the soft-deleted row.

Run:
  DATABASE_URL=postgresql://plane@127.0.0.1:5432/plane_chain_check \
  DJANGO_SETTINGS_MODULE=plane.settings.local uv run python \
  plane/tests/migrations/check_template_chain.py
"""

import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "plane.settings.local")

import django  # noqa: E402

django.setup()

from django.db import connection  # noqa: E402
from django.db.migrations.executor import MigrationExecutor  # noqa: E402
from django.utils import timezone  # noqa: E402

HINT = '<h2>A</h2><p data-hint="RULES &lt;q&gt;">body</p>'


def seed_at_0132():
    executor = MigrationExecutor(connection)
    apps = executor.loader.project_state(("db", "0132_split_page_templates")).apps
    User = apps.get_model("db", "User")
    Workspace = apps.get_model("db", "Workspace")
    Project = apps.get_model("db", "Project")
    ProjectTemplate = apps.get_model("db", "ProjectTemplate")
    ProjectTemplateSection = apps.get_model("db", "ProjectTemplateSection")
    Issue = apps.get_model("db", "Issue")
    Page = apps.get_model("db", "Page")
    DraftIssue = apps.get_model("db", "DraftIssue")
    IssueComment = apps.get_model("db", "IssueComment")

    user = User.objects.create(email="chain@example.com", username="chain")
    workspace = Workspace.objects.create(slug="chain-ws", name="Chain", owner=user)
    project = Project.objects.create(workspace=workspace, identifier="CH", name="Chain")
    template = ProjectTemplate.objects.create(
        project=project, workspace=workspace, name="Default", kind="task", sort_order=0
    )

    headings = ["Same", "Same", "", "alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta"]
    for order, heading in enumerate(headings):
        ProjectTemplateSection.objects.create(template=template, heading=heading, prompt="p", order=order)

    issue_manager = getattr(Issue, "objects", None) or Issue.issue_objects
    issue = issue_manager.create(
        project=project, workspace=workspace, name="item", sequence_id=1, description_html=HINT
    )
    soft = issue_manager.create(
        project=project, workspace=workspace, name="archived", sequence_id=2, description_html=HINT
    )
    issue_manager.filter(pk=soft.pk).update(deleted_at=timezone.now())

    Page.objects.create(workspace=workspace, owned_by=user, name="page", description_html=HINT)
    DraftIssue.objects.create(workspace=workspace, name="draft", description_html=HINT)
    IssueComment.objects.create(project=project, workspace=workspace, issue=issue, comment_html=HINT)

    return workspace, project, template, issue, soft


def main():
    with connection.cursor() as cursor:
        cursor.execute("DROP SCHEMA public CASCADE")
        cursor.execute("CREATE SCHEMA public")

    executor = MigrationExecutor(connection)
    executor.migrate([("db", "0132_split_page_templates")])

    workspace, project, template, issue, soft = seed_at_0132()
    print("seeded sections:", template.sections.count())

    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())

    from plane.db.models import Issue, IssueComment, DraftIssue, Page, ProjectTemplateSection

    sections = ProjectTemplateSection.objects.filter(template_id=template.id).order_by("order")
    keys = [s.key for s in sections]
    print("keys:", keys)
    assert len(keys) == 10
    assert "" not in keys
    assert len(set(keys)) == len(keys)
    assert keys.count("same") == 1 and keys.count("same-2") == 1

    # data-hint stripped everywhere, including the soft-deleted issue.
    page = Page.all_objects.filter(workspace__slug="chain-ws", name="page").first()
    draft = DraftIssue.all_objects.filter(workspace__slug="chain-ws", name="draft").first()
    comment = IssueComment.all_objects.filter(issue_id=str(issue.pk)).first()
    for label, obj in (
        ("issue", Issue.all_objects.get(pk=issue.pk)),
        ("soft-deleted issue", Issue.all_objects.get(pk=soft.pk)),
        ("page", page),
        ("draft", draft),
        ("comment", comment),
    ):
        assert obj is not None, f"{label} missing"
        html = getattr(obj, "description_html", None) or getattr(obj, "comment_html", None) or ""
        assert "data-hint" not in html, f"{label}: {html}"
        assert "body" in html, f"{label} lost content: {html}"

    print("CHAIN CHECK: PASS")


if __name__ == "__main__":
    main()
