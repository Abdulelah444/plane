# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Migration-chain check for the template section ``key`` constraint + data-hint strip.

Drives MigrationExecutor against a scratch database named ``plane_chain_check``:

1. migrate to 0132 (pre-``key`` schema),
2. seed a template with 10 sections (two shared headings, one empty heading) and a
   work item whose description holds the old ``data-hint`` markup,
3. migrate forward to 0137,
4. assert keys are unique/non-empty and ``data-hint`` is stripped.

Run:  DATABASE_URL=postgresql://plane@127.0.0.1:5432/plane_chain_check \
      DJANGO_SETTINGS_MODULE=plane.settings.local uv run python \
      plane/tests/migrations/check_template_chain.py
"""

import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "plane.settings.local")

import django  # noqa: E402

django.setup()

from django.db import connection  # noqa: E402
from django.db.migrations.executor import MigrationExecutor  # noqa: E402


def seed_at_0132():
    executor = MigrationExecutor(connection)
    apps = executor.loader.project_state(("db", "0132_split_page_templates")).apps
    User = apps.get_model("db", "User")
    Workspace = apps.get_model("db", "Workspace")
    Project = apps.get_model("db", "Project")
    ProjectTemplate = apps.get_model("db", "ProjectTemplate")
    ProjectTemplateSection = apps.get_model("db", "ProjectTemplateSection")
    Issue = apps.get_model("db", "Issue")

    user = User.objects.create(email="chain@example.com", username="chain")
    workspace = Workspace.objects.create(slug="chain-ws", name="Chain", owner=user)
    project = Project.objects.create(workspace=workspace, identifier="CH", name="Chain")
    template = ProjectTemplate.objects.create(
        project=project, workspace=workspace, name="Default", kind="task", sort_order=0
    )

    headings = ["Same", "Same", "", "alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta"]
    for order, heading in enumerate(headings):
        ProjectTemplateSection.objects.create(template=template, heading=heading, prompt="p", order=order)

    manager = getattr(Issue, "objects", None) or getattr(Issue, "issue_objects", None)
    issue = manager.create(
        project=project,
        workspace=workspace,
        name="item",
        sequence_id=1,
        description_html='<h2>A</h2><p data-hint="RULES &lt;q&gt;">body</p>',
    )
    return user, workspace, project, template, issue

def main():
    # Ensure a clean scratch DB.
    with connection.cursor() as cursor:
        cursor.execute("DROP SCHEMA public CASCADE")
        cursor.execute("CREATE SCHEMA public")

    # 1. migrate to 0132
    executor = MigrationExecutor(connection)
    executor.migrate([("db", "0132_split_page_templates")])

    # 2. seed
    user, workspace, project, template, issue = seed_at_0132()
    print("seeded template sections:", template.sections.count())

    # 3. migrate forward to the latest (0137)
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())

    # 4. assert using the live model registry (post-migration)
    from plane.db.models import Issue, ProjectTemplateSection

    sections = ProjectTemplateSection.objects.filter(template_id=template.id).order_by("order")
    keys = [s.key for s in sections]
    print("keys:", keys)

    assert len(keys) == 10, f"expected 10 sections, got {len(keys)}"
    assert "" not in keys, f"an empty key remains: {keys}"
    assert len(set(keys)) == len(keys), f"keys not unique: {keys}"
    # "Same" dedups to "same", "same-2"; empty heading -> "section" (or suffixed)
    assert keys.count("same") == 1 and keys.count("same-2") == 1, keys

    issue = Issue.objects.get(pk=issue.pk)
    print("issue html:", issue.description_html)
    assert "data-hint" not in issue.description_html, "data-hint was not stripped"
    assert "body" in issue.description_html, "content was damaged"

    print("CHAIN CHECK: PASS")


if __name__ == "__main__":
    main()
