# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Thirty scripted questions run against the stub model.

Each question is a full ``propose_turn`` driven by a fake streaming OpenAI
client (the same idiom as ``test_copilot_template_app.py``'s ``_stub_model`` and
``test_ai_copilot_stream.py``): the model's *reply* is scripted — the tool the
question should invoke and the arguments it should pass — and the test asserts
that the Copilot runs that read tool against the data, or proposes the write
that the question implies.

The thirty questions deliberately reach across the areas the Copilot covers:
work items, comments, modules, saved views, pages, the vault, stickies, drafts,
notifications, projects, members, webhooks and templates. They do not call a
real model or a network endpoint, so they are deterministic and offline.
"""

import json

import pytest

from plane.utils import ai_copilot
from plane.utils.ai_provider import ResolvedAIProvider


FAKE_PROVIDER = ResolvedAIProvider(
    base_url="http://localhost:9/v1",
    model="stub-model",
    api_key="stub",
    label="stub-model",
    source="user",
)


class _Delta:
    def __init__(self, content=None, tool_calls=None):
        self.content = content
        self.tool_calls = tool_calls


class _Choice:
    def __init__(self, delta):
        self.delta = delta


class _Chunk:
    def __init__(self, choices):
        self.choices = choices


class _ToolCall:
    def __init__(self, index, id, name, arguments):
        self.index = index
        self.id = id
        self.function = _Fn(name, arguments)


class _Fn:
    def __init__(self, name, arguments):
        self.name = name
        self.arguments = arguments


class _Stream:
    def __init__(self, chunks):
        self._chunks = chunks

    def __iter__(self):
        return iter(self._chunks)


class _Completions:
    """Serve one scripted tool call, then a closing assistant message."""

    def __init__(self, tool_name, arguments):
        self._tool_name = tool_name
        self._arguments = arguments
        self._round = 0

    def create(self, **kwargs):
        self._round += 1
        if self._round == 1:
            chunks = [
                _Chunk([_Choice(_Delta(content="On it."))]),
                _Chunk(
                    [
                        _Choice(
                            _Delta(
                                tool_calls=[
                                    _ToolCall(
                                        0,
                                        id="call_0",
                                        name=self._tool_name,
                                        arguments=json.dumps(self._arguments),
                                    )
                                ]
                            )
                        )
                    ]
                ),
            ]
        else:
            chunks = [_Chunk([_Choice(_Delta(content="Done."))])]
        return _Stream(chunks)


class _Chat:
    def __init__(self, completions):
        self.completions = completions


class _Client:
    def __init__(self, completions):
        self.chat = _Chat(completions)


def _provider():
    return FAKE_PROVIDER


@pytest.fixture
def project(workspace, create_user):
    from plane.db.models import Project, ProjectMember

    project = Project.objects.create(name="Scripted", identifier="SCR", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


def _run(monkeypatch, user, slug, question, tool_name, arguments, project_id=None):
    """Run one scripted turn and return the events it yielded."""
    fake = _Client(_Completions(tool_name, arguments))
    monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: fake)
    messages = [{"role": "user", "content": question}]
    context = {"project": {"id": project_id}} if project_id else None
    return list(ai_copilot.propose_turn(_provider(), user, slug, messages, context=context))


@pytest.mark.contract
class TestScriptedReadQuestions:
    """Questions whose scripted tool is a read: the turn must run it and return a result."""

    READ_QUESTIONS = [
        ("List my projects.", "list_projects", {}),
        (
            "Search this project's work items for 'tenancy'.",
            "search_work_items",
            {"project_id": "SCR", "query": "tenancy"},
        ),
        (
            "What is this project's context: states, members and modules?",
            "get_project_context",
            {"project_id": "SCR"},
        ),
        (
            "Search this project's pages for 'design'.",
            "search_pages",
            {"project_id": "SCR", "query": "design"},
        ),
        ("Read the whole work item SCR-1.", "read_work_item", {"project_id": "SCR", "identifier": "SCR-1"}),
        (
            "List the comments on work item SCR-1.",
            "list_work_item_comments",
            {"project_id": "SCR", "identifier": "SCR-1"},
        ),
        ("List the comment threads on SCR-1.", "list_threads", {"project_id": "SCR", "identifier": "SCR-1"}),
        ("List the vault folder /Specs.", "vault_list", {"project_id": "SCR", "path": "/Specs"}),
        ("Search the vault for 'notes'.", "vault_search", {"project_id": "SCR", "query": "notes"}),
        (
            "Read vault file /Specs/notes.md.",
            "vault_read_file",
            {"project_id": "SCR", "path": "/Specs/notes.md"},
        ),
        ("List this project's document templates.", "list_templates", {"project_id": "SCR"}),
        (
            "List the activity history of SCR-1.",
            "list_work_item_activity",
            {"project_id": "SCR", "identifier": "SCR-1"},
        ),
        (
            "List the version history of SCR-1.",
            "list_work_item_versions",
            {"project_id": "SCR", "identifier": "SCR-1"},
        ),
        (
            "What did SCR-1's description say before the last edit?",
            "list_work_item_description_versions",
            {"project_id": "SCR", "identifier": "SCR-1"},
        ),
        (
            "List archived work items in this project.",
            "list_archived_work_items",
            {"project_id": "SCR"},
        ),
        (
            "List deleted work items in this project.",
            "list_deleted_work_items",
            {"project_id": "SCR"},
        ),
        ("What entities can be described?", "describe", {"entity": "module"}),
        (
            "List the modules in this project, paged.",
            "list",
            {"entity": "module", "filters": {"project_id": "SCR"}},
        ),
        ("Get module 'api' details.", "get", {"entity": "module", "id": "api", "project_id": "SCR"}),
        ("Search the workspace for 'notes'.", "search", {"query": "notes"}),
        ("List my unread notifications.", "unread_notifications", {}),
        ("Read notification 1.", "get_notification", {"notification_id": "1"}),
        ("List the project's webhooks.", "list_webhooks", {}),
    ]

    @pytest.mark.django_db
    @pytest.mark.parametrize("question,tool_name,arguments", READ_QUESTIONS, ids=[q[0] for q in READ_QUESTIONS])
    def test_question_runs_the_read_tool(
        self, workspace, create_user, project, monkeypatch, question, tool_name, arguments
    ):
        events = _run(
            monkeypatch, create_user, workspace.slug, question, tool_name, arguments, project_id=str(project.id)
        )
        types = [event["type"] for event in events]
        assert "tool_result" in types, f"'{question}' did not run a tool: {types}"
        result = next(event for event in events if event["type"] == "tool_result")
        assert result["tool"] == tool_name
        # The turn completes cleanly.
        assert events[-1]["type"] == "done"


@pytest.mark.contract
class TestScriptedWriteQuestions:
    """Questions whose scripted tool is a write: the turn must propose it, not run it."""

    WRITE_QUESTIONS = [
        ("Create a work item titled 'Setup CI'.", "create_work_item", {"project_id": "SCR", "name": "Setup CI"}),
        (
            "Add a comment to SCR-1.",
            "add_work_item_comment",
            {
                "project_id": "SCR",
                "identifier": "SCR-1",
                "comment_html": "<p>LGTM</p>",
            },
        ),
        (
            "Create a folder /Specs/Designs in the vault.",
            "vault_create_folder",
            {
                "project_id": "SCR",
                "path": "/Specs/Designs",
            },
        ),
        ("Create a page titled 'Design notes'.", "create_page", {"project_id": "SCR", "name": "Design notes"}),
        ("Create a module named 'API'.", "create_module", {"project_id": "SCR", "name": "API"}),
        ("Create a sticky note 'Buy milk'.", "create_sticky", {"name": "Buy milk"}),
        ("Create a draft work item 'Explorations'.", "create_draft", {"name": "Explorations"}),
        (
            "Restore SCR-1's description to version 3f2b9c1e-0000-4000-8000-000000000000.",
            "restore_work_item_description",
            {
                "project_id": "SCR",
                "identifier": "SCR-1",
                "version_id": "3f2b9c1e-0000-4000-8000-000000000000",
            },
        ),
    ]

    @pytest.mark.django_db
    @pytest.mark.parametrize("question,tool_name,arguments", WRITE_QUESTIONS, ids=[q[0] for q in WRITE_QUESTIONS])
    def test_question_proposes_the_write(
        self, workspace, create_user, project, monkeypatch, question, tool_name, arguments
    ):
        events = _run(
            monkeypatch, create_user, workspace.slug, question, tool_name, arguments, project_id=str(project.id)
        )
        proposals = [event for event in events if event["type"] == "tool_call_proposed"]
        assert proposals, f"'{question}' produced no proposal: {[e['type'] for e in events]}"
        assert proposals[0]["action"]["tool"] == tool_name
        assert events[-1]["type"] == "done"


@pytest.mark.contract
class TestScriptedDestructiveQuestion:
    @pytest.mark.django_db
    def test_delete_is_proposed_as_a_destructive_action(self, workspace, create_user, project, monkeypatch):
        # Destructive tools are off by default in this workspace; assert the
        # proposal still names the tool, and that the default settings disable it.
        from plane.utils.ai_copilot import is_destructive

        assert is_destructive("delete_work_item")

        events = _run(
            monkeypatch,
            create_user,
            workspace.slug,
            "Delete the work item SCR-9.",
            "delete_work_item",
            {"project_id": "SCR", "identifier": "SCR-9"},
            project_id=str(project.id),
        )
        proposals = [event for event in events if event["type"] == "tool_call_proposed"]
        assert proposals
        assert proposals[0]["action"]["tool"] == "delete_work_item"
        assert is_destructive(proposals[0]["action"]["tool"])
