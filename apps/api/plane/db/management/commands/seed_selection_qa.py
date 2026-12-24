# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Idempotent seed for the selection-suggestion QA run.

Creates what the real-app spec needs on top of ``seed_vault_local``:

* the two module documents (``tenancy-module.md`` and ``invitations-module.md``,
  from ``docs/qa/fixtures``) uploaded into the QA vault as markdown files;
* pages built from them, so selecting in a real Page editor works;
* one work item whose description is a templated document (a `templateSection` with
  `data-section-key`) around a Requests table, an open question, a code block and, in
  place of a heading, a second table — every selection the spec makes.
  (No `<h1>`/`<h2>`: a heading the editor parses starts the `@`/`/` suggestion plugin's
  own recursion, unrelated to the selection menu. A test-name table says the same.)

Safe to re-run: each object is found by name/title and only created when missing.
"""

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from plane.db.models import (
    FileAsset,
    Issue,
    Page,
    Profile,
    Project,
    ProjectPage,
    ProjectVaultFile,
    State,
    User,
    Workspace,
)

FIXTURES = Path(settings.BASE_DIR).parent.parent.parent / "docs" / "qa" / "fixtures"

# ruff: noqa: E501
# The work item's own title, so the bug report's case ("selection inside a table cell of a
# work item") is reproducible without retyping a description.
ISSUE_NAME = "Tenancy module"

DESCRIPTION_HTML = """
<section data-template-id="qa-tenancy" data-section-id="what" data-section-key="what">
  <p><strong>Tenancy module — what it is.</strong> The Tenancy module owns who belongs to which workspace and what they may do. Customer admins use it to invite people and change their roles.</p>
</section>
<section data-template-id="qa-tenancy" data-section-id="requests" data-section-key="requests">
  <p><strong>Requests.</strong></p>
  <table>
    <thead><tr><th>#</th><th>Request</th><th>Who</th><th>Refused when</th></tr></thead>
    <tbody>
      <tr><td>R1</td><td>Create an invitation</td><td>A workspace admin</td><td>the email is already a member</td></tr>
      <tr><td>R2</td><td>List invitations</td><td>A workspace admin</td><td>the caller is not an admin</td></tr>
      <tr><td>R3</td><td>Change a member's role</td><td>A workspace admin</td><td>this would leave the workspace with no admin</td></tr>
      <tr><td>R4</td><td>Remove a member</td><td>A workspace admin</td><td>the member still owns a project</td></tr>
    </tbody>
  </table>
</section>
<section data-template-id="qa-tenancy" data-section-id="invite" data-section-key="invite">
  <p><strong>Invite people.</strong></p>
  <p>Invitations expire after seven days.</p>
  <p><span data-open="true"><strong>OPEN</strong> — Should an admin be able to extend an invitation's expiry?</span></p>
</section>
<section data-template-id="qa-tenancy" data-section-id="key" data-section-key="key">
  <p><strong>Your key.</strong></p>
  <pre><code>export function canInvite(member: Member, invites: Invitation[]): boolean {
  return invites.some((invite) => invite.email === member.email);
}</code></pre>
</section>
<section data-template-id="qa-tenancy" data-section-id="tests" data-section-key="tests">
  <p><strong>Tests.</strong></p>
  <table>
    <thead><tr><th>case</th><th>expectation</th></tr></thead>
    <tbody>
      <tr><td>an admin invites a new address</td><td>the invitation is created</td></tr>
      <tr><td>a non-admin invites</td><td>refused with 403</td></tr>
      <tr><td>an expired invitation is accepted</td><td>refused</td></tr>
      <tr><td>a member learns when someone leaves the workspace</td><td>the member is told</td></tr>
    </tbody>
  </table>
</section>
""".strip()


def _markdown_to_html(markdown: str) -> str:
    """A small Markdown → HTML for the two fixtures: headings, tables, code, paragraphs."""
    lines = markdown.splitlines()
    out: list[str] = []
    in_code = False
    code: list[str] = []
    table: list[str] = []

    def flush_table() -> None:
        nonlocal table
        if not table:
            return
        rows = [row.strip().strip("|").split("|") for row in table]
        table = []
        header, body = rows[0], [row for row in rows[1:] if not set("".join(row)) <= {"-", " "}]
        out.append(
            "<table><thead><tr>" + "".join(f"<th>{cell.strip()}</th>" for cell in header) + "</tr></thead><tbody>"
        )
        for row in body:
            out.append("<tr>" + "".join(f"<td>{cell.strip()}</td>" for cell in row) + "</tr>")
        out.append("</tbody></table>")

    for raw in lines:
        line = raw.rstrip()
        if line.startswith("```"):
            if in_code:
                out.append("<pre><code>" + "\n".join(code) + "</code></pre>")
                code = []
                in_code = False
            else:
                flush_table()
                in_code = True
            continue
        if in_code:
            code.append(line)
            continue
        if line.startswith("|"):
            table.append(line)
            continue
        flush_table()
        if not line.strip():
            continue
        if line.startswith("### "):
            out.append(f"<h3>{line[4:]}</h3>")
        elif line.startswith("## "):
            out.append(f"<h2>{line[3:]}</h2>")
        elif line.startswith("# "):
            out.append(f"<h1>{line[2:]}</h1>")
        elif line.startswith("OPEN:"):
            out.append(f'<p><span data-open="true">{line.rstrip()}</span></p>')
        else:
            out.append(f"<p>{line}</p>")
    flush_table()
    if code:
        out.append("<pre><code>" + "\n".join(code) + "</code></pre>")
    return "".join(out)


class Command(BaseCommand):
    help = "Seed the vault documents, pages and work item the selection-suggestion QA run needs."

    def handle(self, *args, **options):
        user = User.objects.filter(email="qa@example.com").first()
        workspace = Workspace.objects.filter(slug="qa-workspace").first()
        if user is None or workspace is None:
            raise CommandError("Run seed_vault_local first: it creates qa@example.com and qa-workspace.")
        project = Project.objects.filter(workspace=workspace, identifier="QA").first()
        if project is None:
            raise CommandError("Run seed_vault_local first: it creates the QA project.")

        # An onboarded profile is what lets the app open straight onto the project
        # instead of the "create your profile" step.
        profile = Profile.objects.filter(user=user).first()
        if profile is not None and not profile.is_onboarded:
            profile.is_onboarded = True
            profile.save(update_fields=["is_onboarded"])

        for name in ("tenancy-module.md", "invitations-module.md"):
            path = FIXTURES / name
            if not path.exists():
                raise CommandError(f"Missing fixture {path}")
            if ProjectVaultFile.objects.filter(
                workspace=workspace, project=project, name=name, deleted_at__isnull=True
            ).exists():
                continue
            self._upload(user, workspace, project, name, path.read_bytes())

        for name, title in (("tenancy-module.md", "Tenancy module"), ("invitations-module.md", "Invitations module")):
            path = FIXTURES / name
            html = _markdown_to_html(path.read_text(encoding="utf-8"))
            self._reset_page_body(workspace, title, html)
            if Page.objects.filter(workspace=workspace, name=title, deleted_at__isnull=True).exists():
                continue
            page = Page.objects.create(
                workspace=workspace,
                name=title,
                description_html=html,
                description_stripped=path.read_text(encoding="utf-8")[:2000],
                owned_by=user,
            )
            # A page is only reachable from a project when this link row exists.
            ProjectPage.objects.create(workspace=workspace, project=project, page=page)

        for page in Page.objects.filter(workspace=workspace, name__in=["Tenancy module", "Invitations module"]):
            if not ProjectPage.objects.filter(project=project, page=page, deleted_at__isnull=True).exists():
                ProjectPage.objects.create(workspace=workspace, project=project, page=page)

        # The work item's description, back to the fixture if a run edited it.
        issue = Issue.objects.filter(project=project, name=ISSUE_NAME, deleted_at__isnull=True).first()
        if issue is not None and issue.description_html != DESCRIPTION_HTML:
            issue.description_html = DESCRIPTION_HTML
            issue.save(update_fields=["description_html"])

        if issue is None:
            state = State.objects.filter(project=project, group="started", deleted_at__isnull=True).first()
            if state is None:
                state = State.objects.filter(project=project, group="started").first() or State.objects.create(
                    project=project, name="In Progress", group="started", default=True
                )
            Issue.objects.create(
                project=project,
                workspace=workspace,
                name=ISSUE_NAME,
                description_html=DESCRIPTION_HTML,
                state=state,
                created_by=user,
            )

        self.stdout.write(
            self.style.SUCCESS(
                "Seeded: vault documents, pages 'Tenancy module' / 'Invitations module', work item 'Tenancy module'"
            )
        )

    def _reset_page_body(self, workspace, title: str, html: str) -> None:
        """Point an existing page at the fixture's HTML (only when it differs).

        A page body lives in the database *and* in the live server's collaborative binary,
        which wins on load; `test:seed` resets both so a run starts from the fixture.
        """
        page = Page.objects.filter(workspace=workspace, name=title, deleted_at__isnull=True).first()
        if page is None or (page.description_html == html and page.description_binary is None):
            return
        page.description_html = html
        # None is what a freshly seeded page has (its binary is born from the HTML on load).
        page.description_binary = None
        page.save(update_fields=["description_html", "description_binary"])

    def _upload(self, user, workspace, project, name: str, content: bytes) -> None:
        asset = FileAsset.objects.create(
            attributes={"name": name, "type": "text/markdown", "size": len(content)},
            asset=f"qa/{name}",
            size=len(content),
            user=user,
            created_by=user,
            entity_type=FileAsset.EntityTypeContext.PROJECT_VAULT,
            project=project,
            workspace=workspace,
            is_uploaded=True,
        )
        ProjectVaultFile.objects.create(workspace=workspace, project=project, asset=asset, name=name)
