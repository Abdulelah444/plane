# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The Copilot in comment threads (C7).

``@copilot`` in a comment makes the Copilot reply inside that same thread as
its own bot author, with a thinking state while it works. The model is given
the thread context (quote or spot, the section around it, the whole thread and
the document outline), may use read tools, and never edits the document
itself: a change is proposed as an approval card inside the thread. One reply
per mention, and no thread is ever started unasked.

The model is scripted (the same fake streaming OpenAI client the scripted
questions use), so the runs are deterministic and offline.
"""

import json
import uuid
from pathlib import Path
from unittest import mock

import pytest
from rest_framework import status
from rest_framework.test import APIClient

from plane.bgtasks.copilot_thread_task import run_copilot_thread_reply
from plane.db.models import (
    CopilotProposal,
    CopilotThreadRun,
    Issue,
    Page,
    PageComment,
    Project,
    ProjectMember,
    ProjectPage,
    User,
)
from plane.utils import ai_copilot
from plane.utils.ai_provider import ResolvedAIProvider
from plane.utils.copilot_thread import (
    mentions_copilot,
    section_around,
    thread_screen_context,
)

FAKE_PROVIDER = ResolvedAIProvider(
    base_url="http://localhost:9/v1",
    model="stub-model",
    api_key="stub",
    label="stub-model",
    source="user",
)

BODY = (
    "<h1>Release plan</h1>"
    "<p>The release train ships every Friday at noon and rolls out to canary first.</p>"
    "<h2>Rollback</h2>"
    "<p>If the canary fails, flip the feature flag back to the previous build.</p>"
)


# -- the scripted streaming client -------------------------------------------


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
    """Serve a scripted list of rounds and record every request's messages."""

    def __init__(self, rounds):
        self._rounds = list(rounds)
        self.requests: list[dict] = []

    def create(self, **kwargs):
        self.requests.append(kwargs)
        index = len(self.requests) - 1
        round_ = self._rounds[index] if index < len(self._rounds) else {"content": "Done."}
        if "tool" in round_:
            chunks = [
                _Chunk([_Choice(_Delta(content=round_.get("content") or None))]),
                _Chunk(
                    [
                        _Choice(
                            _Delta(
                                tool_calls=[
                                    _ToolCall(
                                        0,
                                        id=f"call_{index}",
                                        name=round_["tool"],
                                        arguments=json.dumps(round_.get("args") or {}),
                                    )
                                ]
                            )
                        )
                    ]
                ),
            ]
        else:
            chunks = [_Chunk([_Choice(_Delta(content=round_.get("content") or ""))])]
        return _Stream(chunks)


class _Chat:
    def __init__(self, completions):
        self.completions = completions


class _Client:
    def __init__(self, completions):
        self.chat = _Chat(completions)


def _script(monkeypatch, *rounds):
    completions = _Completions(rounds)
    fake = _Client(completions)
    monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: fake)
    return completions


# -- fixtures ----------------------------------------------------------------


@pytest.fixture(autouse=True)
def _quiet_tasks():
    with (
        mock.patch("plane.app.views.page.comment.page_comment_notifications.delay") as notify,
        mock.patch("plane.app.views.page.comment.page_comment_resolved_notifications.delay"),
        mock.patch("plane.bgtasks.copilot_thread_task._notify_page_reply"),
    ):
        yield notify


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(name="Thread copilot", identifier="TC", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
    return project


@pytest.fixture
def page(project, workspace, create_user):
    page = Page.objects.create(
        workspace=workspace,
        owned_by=create_user,
        access=Page.PUBLIC_ACCESS,
        name="Release plan",
        description_html=BODY,
    )
    ProjectPage.objects.create(workspace=workspace, project=project, page=page)
    return page


@pytest.fixture
def issue(project, workspace, create_user):
    issue = Issue(name="Deploy notes", project=project, workspace=workspace, description_html=BODY)
    issue.save(created_by_id=create_user.id)
    return issue


def _client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _comments_url(slug, project_id, page_id):
    return f"/api/workspaces/{slug}/projects/{project_id}/pages/{page_id}/comments/"


def _copilot_url(slug, project_id, page_id):
    return f"/api/workspaces/{slug}/projects/{project_id}/pages/{page_id}/comment-copilot/"


def _issue_comments_url(slug, project_id, issue_id):
    return f"/api/workspaces/{slug}/projects/{project_id}/issues/{issue_id}/description-comments/"


def _issue_copilot_url(slug, project_id, issue_id):
    return f"/api/workspaces/{slug}/projects/{project_id}/issues/{issue_id}/description-comments/copilot/"


def _post_page_comment(client, workspace, project, page, thread_id, html, anchor=None):
    payload = {"comment_html": html, "thread_id": thread_id} if anchor is None else {"comment_html": html, "anchor": anchor}
    return client.post(_comments_url(workspace.slug, project.id, page.id), payload, format="json")


def _trigger(client, workspace, project, page, mention_html="<p><mention-component id='m' entity_identifier='x' entity_name='copilot'></mention-component> @copilot please check this</p>"):
    """Start a quoted thread with a mention; returns the thread id."""
    thread_id = str(uuid.uuid4())
    response = client.post(
        _comments_url(workspace.slug, project.id, page.id),
        {
            "comment_html": mention_html,
            "anchor": {
                "kind": "range",
                "thread_id": thread_id,
                "quoted_text": "ships every Friday at noon",
                "prefix": "The release train ",
                "suffix": " and rolls out",
            },
        },
        format="json",
    )
    assert response.status_code == status.HTTP_201_CREATED, response.data
    return thread_id, response.data["id"]


# -- unit: mention detection and context --------------------------------------


@pytest.mark.unit
class TestMentionDetection:
    @pytest.mark.parametrize(
        "text,expected",
        [
            ("@copilot what does this mean?", True),
            ("@Copilot can you review", True),
            ("hey @COPILOT look", True),
            ("(@copilot)", True),
            ("@copilots is not the bot", False),
            ("email me at me@copilot.com", False),
            ("no mention here", False),
            ("", False),
        ],
    )
    def test_mention_is_a_lowercase_or_any_case_typed_at_copilot(self, text, expected):
        assert mentions_copilot(text) is expected

    def test_section_around_returns_the_narrowest_heading_the_quote_sits_in(self):
        markdown = (
            "# Release plan\n\nThe release train ships every Friday at noon.\n\n"
            "## Rollback\n\nIf the canary fails, flip the flag back."
        )
        section = section_around(markdown, "ships every Friday")
        assert section["name"] == "Release plan"
        assert "ships every Friday" in section["text"]
        # An anchor under the nested heading takes the narrower section.
        nested = section_around(markdown, "flip the flag")
        assert nested["name"] == "Rollback"
        assert "ships every Friday" not in nested["text"]
        assert section_around(markdown, "not in the document") is None


# -- context: quote or spot, section, thread, outline ------------------------


@pytest.mark.contract
@pytest.mark.django_db
class TestThreadContext:
    def test_the_context_is_quote_section_thread_and_outline(self, project, page, create_user):
        comments = [
            PageComment.objects.create(
                page=page,
                actor=create_user,
                comment_html="<p>The release train ships every Friday at noon and rolls out to canary first.</p>",
                thread_id="t-1",
                anchor_kind="range",
                quoted_text="ships every Friday at noon",
                anchor_prefix="The release train ",
                anchor_suffix=" and rolls out",
            ),
            PageComment.objects.create(
                page=page, actor=create_user, comment_html="<p><b>@copilot</b> what is the rollback?</p>", thread_id="t-1", anchor_kind="range"
            ),
        ]
        context = thread_screen_context(
            target_kind="page",
            target_id=page.id,
            title=page.name,
            body_html=BODY,
            thread_id="t-1",
            comments=comments,
        )
        thread_layer = context["screen"][0]
        assert thread_layer["type"] == "comment_thread"
        summary = thread_layer["summary"]
        assert summary["anchor"]["kind"] == "range"
        assert summary["anchor"]["quoted_text"] == "ships every Friday at noon"
        # the section around the quote (heading "Release plan" through its body)
        assert summary["section"]["name"].lower() == "release plan"
        assert "ships every Friday" in summary["section"]["text"]
        # the whole thread, oldest first
        assert len(summary["thread"]) == 2
        assert "@copilot" in summary["thread"][1]["text"]
        # the document outline: both headings
        names = [item["name"] for item in summary["outline"]]
        assert "Release plan" in names and "Rollback" in names
        # the document layer follows so its read tools load
        assert context["screen"][1]["type"] == "page"
        assert context["screen"][1]["id"] == str(page.id)

    def test_a_spot_thread_carries_its_prefix_and_suffix_as_context(self, project, page, create_user):
        root = PageComment.objects.create(
            page=page,
            actor=create_user,
            comment_html="<p><mention-component id='a' entity_identifier='b' entity_name='copilot'></mention-component> @copilot review this spot</p>",
            thread_id="spot-1",
            anchor_kind="spot",
            quoted_text="",
            anchor_prefix="flip the feature flag ",
            anchor_suffix="back to the previous build",
        )
        context = thread_screen_context(
            target_kind="page",
            target_id=page.id,
            title=page.name,
            body_html=BODY,
            thread_id="spot-1",
            comments=[root],
        )
        summary = context["screen"][0]["summary"]
        assert summary["anchor"]["kind"] == "spot"
        assert summary["anchor"]["quoted_text"] == ""
        assert summary["anchor"]["prefix"] == "flip the feature flag "
        assert summary["anchor"]["suffix"] == "back to the previous build"
        # the anchor sits in the Rollback section (located by its spot context)
        assert summary["section"]["name"].lower() == "rollback"


# -- the run: bot author, thinking state, one reply ---------------------------


@pytest.mark.contract
@pytest.mark.django_db
class TestThreadReplyRun:
    def test_a_mention_queues_one_reply_task_and_the_bot_answers_in_the_thread(
        self, project, page, create_user, workspace, monkeypatch, _quiet_tasks
    ):
        client = _client_for(create_user)
        queued: list[dict] = []
        with mock.patch("plane.bgtasks.copilot_thread_task.copilot_thread_reply.delay", side_effect=lambda **kw: queued.append(kw)):
            thread_id, trigger_id = _trigger(client, workspace, project, page)

        assert len(queued) == 1
        assert queued[0]["thread_id"] == thread_id
        assert queued[0]["trigger_comment_id"] == str(trigger_id)

        # A plain mention-less comment queues nothing and never starts a thread.
        response = client.post(
            _comments_url(workspace.slug, project.id, page.id),
            {
                "comment_html": "<p>Just a comment</p>",
                "anchor": {"kind": "range", "thread_id": str(uuid.uuid4()), "quoted_text": "canary first"},
            },
            format="json",
        )
        assert response.status_code == status.HTTP_201_CREATED
        assert len(queued) == 1
        assert CopilotThreadRun.objects.count() == 0

        completions = _script(monkeypatch, {"content": "The canary rolls out first; **flip the flag** if it fails."})
        page.refresh_from_db()
        page_html_before_run = page.description_html
        run = run_copilot_thread_reply(trigger_id, "page", page.id, project.id, thread_id, create_user.id, provider=FAKE_PROVIDER)

        assert run.status == CopilotThreadRun.STATUS_DONE
        run.refresh_from_db()
        bot = User.objects.get(pk=run.reply_comment.actor_id)
        assert bot.is_bot is True
        assert bot.display_name == "Copilot"
        assert bot.id != create_user.id

        reply = run.reply_comment
        reply.refresh_from_db()
        assert reply.thread_id == thread_id
        assert reply.anchor_kind == "range"
        assert reply.quoted_text == "ships every Friday at noon"
        assert "flip the flag" in reply.comment_html
        assert "<strong>flip the flag</strong>" in reply.comment_html

        # One reply only: the thread holds the mention and the bot's answer.
        thread = PageComment.objects.filter(page=page, thread_id=thread_id, deleted_at__isnull=True)
        assert thread.count() == 2
        assert thread.filter(actor=bot).count() == 1
        # The run itself never edited the document (only the mention's own mark
        # was already placed when its comment was posted).
        page.refresh_from_db()
        assert page.description_html == page_html_before_run
        assert page.name == "Release plan"

        # The context the model actually received: thread, quote, section, outline.
        system = completions.requests[0]["messages"][0]["content"]
        assert "comment thread" in system.lower()
        assert "approval card" in system
        screen = completions.requests[0]["messages"][-1]["content"]
        assert "ships every Friday at noon" in screen
        assert "Rollback" in screen
        assert "@copilot please check this" in screen
        assert "section around" in screen
        assert "outline" in screen
        # The mentioning user's provider ran it and the text is a thread reply.
        assert completions.requests[0]["messages"][1]["role"] == "user"
        assert "mentioned you" in completions.requests[0]["messages"][1]["content"]
        # The page layer loaded the page tools for reads.
        assert any(tool["function"]["name"] == "read_page" for tool in completions.requests[0]["tools"])

    def test_the_thinking_state_is_the_bot_reply_row_while_it_works(self, project, page, create_user, monkeypatch):
        client = _client_for(create_user)
        thread_id, trigger_id = _trigger(client, project.workspace, project, page)
        seen = {}

        def _slow_turn(*args, **kwargs):
            # Called before the model runs the turn: the thinking row is visible.
            reply = CopilotThreadRun.objects.get(trigger_comment_id=trigger_id).reply_comment
            seen["html"] = reply.comment_html
            seen["actor_is_bot"] = getattr(reply.actor, "is_bot", False)
            seen["status"] = CopilotThreadRun.objects.get(trigger_comment_id=trigger_id).status
            yield {"type": "text_delta", "text": "All good."}
            yield {"type": "done", "proposed": [], "usage": {}}

        monkeypatch.setattr(ai_copilot, "propose_turn", _slow_turn)
        run_copilot_thread_reply(trigger_id, "page", page.id, project.id, thread_id, create_user.id, provider=FAKE_PROVIDER)
        assert seen == {"html": "", "actor_is_bot": True, "status": CopilotThreadRun.STATUS_THINKING}
        reply = CopilotThreadRun.objects.get(trigger_comment_id=trigger_id).reply_comment
        reply.refresh_from_db()
        assert reply.comment_html == "<p>All good.</p>"

    def test_a_second_delivery_of_the_same_mention_posts_no_second_reply(self, project, page, create_user, monkeypatch):
        client = _client_for(create_user)
        thread_id, trigger_id = _trigger(client, project.workspace, project, page)
        _script(monkeypatch, {"content": "First answer."})
        run_copilot_thread_reply(trigger_id, "page", page.id, project.id, thread_id, create_user.id, provider=FAKE_PROVIDER)
        again = run_copilot_thread_reply(trigger_id, "page", page.id, project.id, thread_id, create_user.id, provider=FAKE_PROVIDER)
        assert CopilotThreadRun.objects.filter(trigger_comment_id=trigger_id).count() == 1
        assert PageComment.objects.filter(page=page, thread_id=thread_id, deleted_at__isnull=True).count() == 2
        assert again.reply_comment_id is not None

    def test_a_second_mention_in_the_same_thread_gets_its_own_reply(self, project, page, create_user, monkeypatch):
        client = _client_for(create_user)
        thread_id, trigger_id = _trigger(client, project.workspace, project, page)
        response = client.post(
            _comments_url(project.workspace.slug, project.id, page.id),
            {"comment_html": "<p>@copilot and one more thing?</p>", "thread_id": thread_id},
            format="json",
        )
        assert response.status_code == status.HTTP_201_CREATED
        _script(monkeypatch, {"content": "First answer."}, {"content": "Second answer."})
        run_copilot_thread_reply(trigger_id, "page", page.id, project.id, thread_id, create_user.id, provider=FAKE_PROVIDER)
        run_copilot_thread_reply(response.data["id"], "page", page.id, project.id, thread_id, create_user.id, provider=FAKE_PROVIDER)
        assert CopilotThreadRun.objects.count() == 2
        assert PageComment.objects.filter(page=page, thread_id=thread_id, actor__is_bot=True).count() == 2

    def test_editing_a_mention_in_queues_once_and_keeps_it_in_sync(self, project, page, create_user, _quiet_tasks):
        client = _client_for(create_user)
        thread_id = str(uuid.uuid4())
        first = client.post(
            _comments_url(project.workspace.slug, project.id, page.id),
            {
                "comment_html": "<p>Original wording</p>",
                "anchor": {"kind": "range", "thread_id": thread_id, "quoted_text": "canary first"},
            },
            format="json",
        )
        assert first.status_code == status.HTTP_201_CREATED
        queued = []
        with mock.patch("plane.bgtasks.copilot_thread_task.copilot_thread_reply.delay", side_effect=lambda **kw: queued.append(kw)):
            edited = client.patch(
                f"{_comments_url(project.workspace.slug, project.id, page.id)}{first.data['id']}/",
                {"comment_html": "<p>@copilot could you review this?</p>"},
                format="json",
            )
            assert edited.status_code == status.HTTP_200_OK
            assert len(queued) == 1
            # An edit that keeps the mention asks for nothing new.
            edited_again = client.patch(
                f"{_comments_url(project.workspace.slug, project.id, page.id)}{first.data['id']}/",
                {"comment_html": "<p>@copilot please review ASAP</p>"},
                format="json",
            )
            assert edited_again.status_code == status.HTTP_200_OK
            assert len(queued) == 1

    def test_the_bot_reply_to_a_mention_never_triggers_itself(self, project, page, create_user, monkeypatch):
        client = _client_for(create_user)
        thread_id, trigger_id = _trigger(client, project.workspace, project, page)
        # The model's answer includes the literal @copilot — the bot-authored
        # reply must never queue another run (no loop).
        _script(monkeypatch, {"content": "Thanks for the @copilot mention."})
        run_copilot_thread_reply(trigger_id, "page", page.id, project.id, thread_id, create_user.id, provider=FAKE_PROVIDER)
        reply = CopilotThreadRun.objects.get(trigger_comment_id=trigger_id).reply_comment
        bot = reply.actor
        queued = []
        from plane.app.views.page.comment import PageCommentViewSet

        view = PageCommentViewSet()
        view.target_kind = "page"
        request = mock.Mock(user=bot)
        with mock.patch(
            "plane.bgtasks.copilot_thread_task.copilot_thread_reply.delay", side_effect=lambda **kw: queued.append(kw)
        ):
            view.trigger_copilot(request, project.id, page, reply, thread_id)
        assert queued == []
        # And the task itself also refuses a bot-authored trigger.
        assert run_copilot_thread_reply(reply.id, "page", page.id, project.id, thread_id, bot.id, provider=FAKE_PROVIDER) is None
        assert CopilotThreadRun.objects.filter(trigger_comment=reply).count() == 0

    def test_without_a_provider_the_reply_says_so_and_the_run_is_an_error(self, project, page, create_user, monkeypatch):
        client = _client_for(create_user)
        thread_id, trigger_id = _trigger(client, project.workspace, project, page)
        monkeypatch.setattr(
            "plane.bgtasks.copilot_thread_task.require_personal_provider",
            lambda user, task="chat": (_ for _ in ()).throw(
                __import__("plane.utils.ai_provider", fromlist=["AIProviderError"]).AIProviderError(
                    "Configure a personal AI provider to use the copilot.", code="personal_provider_required"
                )
            ),
        )
        run = run_copilot_thread_reply(trigger_id, "page", page.id, project.id, thread_id, create_user.id)
        run.refresh_from_db()
        assert run.status == CopilotThreadRun.STATUS_ERROR
        reply = run.reply_comment
        reply.refresh_from_db()
        assert "Configure a personal AI provider" in reply.comment_html

    def test_a_work_item_description_thread_works_the_same(self, project, issue, create_user, monkeypatch):
        client = _client_for(create_user)
        thread_id = str(uuid.uuid4())
        response = client.post(
            _issue_comments_url(project.workspace.slug, project.id, issue.id),
            {
                "comment_html": "<p>@copilot is the rollback documented?</p>",
                "anchor": {"kind": "range", "thread_id": thread_id, "quoted_text": "canary first"},
            },
            format="json",
        )
        assert response.status_code == status.HTTP_201_CREATED, response.data
        trigger_id = response.data["id"]
        _script(monkeypatch, {"content": "Yes — see the **Rollback** section."})
        run = run_copilot_thread_reply(trigger_id, "issue", issue.id, project.id, thread_id, create_user.id, provider=FAKE_PROVIDER)
        assert run.status == CopilotThreadRun.STATUS_DONE
        reply = run.reply_comment
        reply.refresh_from_db()
        assert reply.issue_id == issue.id
        assert reply.actor.is_bot is True
        assert "Rollback" in reply.comment_html
        runs = client.get(_issue_copilot_url(project.workspace.slug, project.id, issue.id))
        assert runs.status_code == status.HTTP_200_OK
        assert len(runs.data["runs"]) == 1


# -- never edits the document: a change is an approval card in the thread ------


@pytest.mark.contract
@pytest.mark.django_db
class TestThreadApprovalCard:
    def _card_run(self, client, workspace, project, page, create_user, monkeypatch):
        thread_id, trigger_id = _trigger(client, workspace, project, page)
        completions = _script(
            monkeypatch,
            {
                "content": "I suggest renaming the page, as proposed.",
                "tool": "update_page",
                "args": {"project_id": str(project.id), "page_id": str(page.id), "name": "Friday release plan"},
            },
        )
        run = run_copilot_thread_reply(trigger_id, "page", page.id, project.id, thread_id, create_user.id, provider=FAKE_PROVIDER)
        run.refresh_from_db()
        return thread_id, trigger_id, run, completions

    def test_a_proposed_change_is_a_card_and_the_document_untouched(self, project, page, create_user, monkeypatch):
        client = _client_for(create_user)
        thread_id, trigger_id, run, _ = self._card_run(client, project.workspace, project, page, create_user, monkeypatch)

        page.refresh_from_db()
        assert page.name == "Release plan"  # never edited by the run itself
        assert PageComment.objects.filter(page=page, thread_id=thread_id, actor__is_bot=True).count() == 1
        assert PageComment.objects.filter(page=page, actor__is_bot=True).count() == 1  # no extra thread started

        proposal = CopilotProposal.objects.get(thread_run=run)
        assert proposal.source == "thread"
        assert proposal.status == CopilotProposal.STATUS_PENDING

        cards = client.get(_copilot_url(project.workspace.slug, project.id, page.id))
        assert cards.status_code == status.HTTP_200_OK, cards.data
        assert len(cards.data["runs"]) == 1
        card = cards.data["runs"][0]["cards"][0]
        assert card["id"] == str(proposal.id)
        assert card["tool"] == "update_page"
        assert card["status"] == "waiting"
        assert "Update page" in card["description"]
        assert card["arguments"]["name"] == "Friday release plan"
        # The card's run is anchored to the bot reply, so the thread UI can place it there.
        assert cards.data["runs"][0]["reply_comment_id"] == str(run.reply_comment_id)

    def test_approving_the_card_applies_the_change_once(self, project, page, create_user, monkeypatch):
        client = _client_for(create_user)
        thread_id, trigger_id, run, _ = self._card_run(client, project.workspace, project, page, create_user, monkeypatch)
        proposal = CopilotProposal.objects.get(thread_run=run)
        url = _copilot_url(project.workspace.slug, project.id, page.id)

        approved = client.post(url, {"proposal_id": str(proposal.id), "outcome": "approved"}, format="json")
        assert approved.status_code == status.HTTP_200_OK, approved.data
        assert approved.data["status"] == "approved"
        page.refresh_from_db()
        assert page.name == "Friday release plan"

        # A double approve replays the stored result and never runs the write twice.
        again = client.post(url, {"proposal_id": str(proposal.id), "outcome": "approved"}, format="json")
        assert again.status_code == status.HTTP_200_OK
        assert again.data["status"] == "approved"
        proposal.refresh_from_db()
        assert proposal.status == CopilotProposal.STATUS_APPLIED

        cards = client.get(url).data["runs"][0]["cards"][0]
        assert cards["status"] == "approved"

    def test_rejecting_the_card_leaves_the_document_alone(self, project, page, create_user, monkeypatch):
        client = _client_for(create_user)
        thread_id, trigger_id, run, _ = self._card_run(client, project.workspace, project, page, create_user, monkeypatch)
        proposal = CopilotProposal.objects.get(thread_run=run)
        url = _copilot_url(project.workspace.slug, project.id, page.id)

        rejected = client.post(url, {"proposal_id": str(proposal.id), "outcome": "rejected"}, format="json")
        assert rejected.status_code == status.HTTP_200_OK, rejected.data
        assert rejected.data["status"] == "rejected"
        page.refresh_from_db()
        assert page.name == "Release plan"
        proposal.refresh_from_db()
        assert proposal.status == CopilotProposal.STATUS_REJECTED

    def test_a_card_cannot_be_decided_through_another_documents_endpoint(self, project, page, create_user, monkeypatch, workspace):
        client = _client_for(create_user)
        thread_id, trigger_id, run, _ = self._card_run(client, workspace, project, page, create_user, monkeypatch)
        proposal = CopilotProposal.objects.get(thread_run=run)
        other = Page.objects.create(workspace=workspace, owned_by=create_user, access=Page.PUBLIC_ACCESS, name="Other")
        ProjectPage.objects.create(workspace=workspace, project=project, page=other)
        response = client.post(
            _copilot_url(workspace.slug, project.id, other.id),
            {"proposal_id": str(proposal.id), "outcome": "approved"},
            format="json",
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND
        page.refresh_from_db()
        assert page.name == "Release plan"

    def test_a_card_needs_an_approved_rejected_or_skipped_outcome(self, project, page, create_user, monkeypatch):
        client = _client_for(create_user)
        thread_id, trigger_id, run, _ = self._card_run(client, project.workspace, project, page, create_user, monkeypatch)
        proposal = CopilotProposal.objects.get(thread_run=run)
        url = _copilot_url(project.workspace.slug, project.id, page.id)
        response = client.post(url, {"proposal_id": str(proposal.id), "outcome": "maybe"}, format="json")
        assert response.status_code == status.HTTP_400_BAD_REQUEST


# -- read tools are allowed -----------------------------------------------------


@pytest.mark.contract
@pytest.mark.django_db
class TestThreadReadTools:
    def test_the_reply_may_read_the_document_with_a_read_tool(self, project, page, create_user, monkeypatch):
        client = _client_for(create_user)
        thread_id, trigger_id = _trigger(client, project.workspace, project, page)
        completions = _script(
            monkeypatch,
            {
                "tool": "read_page",
                "args": {"project_id": str(project.id), "page_id": str(page.id)},
            },
            {"content": "The rollback flips the feature flag back to the previous build."},
        )
        run = run_copilot_thread_reply(trigger_id, "page", page.id, project.id, thread_id, create_user.id, provider=FAKE_PROVIDER)
        assert run.status == CopilotThreadRun.STATUS_DONE
        reply = run.reply_comment
        reply.refresh_from_db()
        assert "flip the feature flag" not in reply.comment_html  # answer text, not the tool dump
        assert "rollback" in reply.comment_html.lower()
        # The second round is the model's turn after the read ran.
        assert len(completions.requests) >= 2
        tool_messages = [m for m in completions.requests[1]["messages"] if m.get("role") == "tool"]
        assert tool_messages and "Release plan" in tool_messages[0]["content"]


# -- proof: a scripted thread with a mention and the reply, as text ------------


@pytest.mark.contract
@pytest.mark.django_db
class TestScriptedThreadProof:
    def test_a_scripted_thread_with_a_mention_and_the_reply_as_text(self, project, page, create_user, monkeypatch):
        client = _client_for(create_user)
        thread_id = str(uuid.uuid4())
        opened = client.post(
            _comments_url(project.workspace.slug, project.id, page.id),
            {
                "comment_html": "<p>Should the canary gate the release?</p>",
                "anchor": {
                    "kind": "range",
                    "thread_id": thread_id,
                    "quoted_text": "ships every Friday at noon",
                    "prefix": "The release train ",
                    "suffix": " and rolls out",
                },
            },
            format="json",
        )
        assert opened.status_code == status.HTTP_201_CREATED
        mention = client.post(
            _comments_url(project.workspace.slug, project.id, page.id),
            {
                "comment_html": (
                    "<p><mention-component id='c' entity_identifier='x' entity_name='copilot'></mention-component> "
                    "@copilot can you check the Rollback section and suggest the change?</p>"
                ),
                "thread_id": thread_id,
            },
            format="json",
        )
        assert mention.status_code == status.HTTP_201_CREATED
        trigger_id = mention.data["id"]

        _script(
            monkeypatch,
            {
                "content": "The Rollback section says to flip the feature flag back. I suggest renaming the page.",
                "tool": "update_page",
                "args": {"project_id": str(project.id), "page_id": str(page.id), "name": "Friday release plan"},
            },
        )
        run = run_copilot_thread_reply(trigger_id, "page", page.id, project.id, thread_id, create_user.id, provider=FAKE_PROVIDER)
        assert run.status == CopilotThreadRun.STATUS_DONE

        rows = list(
            PageComment.objects.filter(page=page, thread_id=thread_id, deleted_at__isnull=True)
            .select_related("actor")
            .order_by("created_at", "id")
        )
        lines = []
        for row in rows:
            author = row.actor.display_name or row.actor.email
            if row.actor.is_bot:
                author = f"{author} (bot)"
            body = row.comment_stripped or ""
            lines.append(f"{author}: {body.strip()}")
        cards = CopilotProposal.objects.filter(thread_run=run)
        for card in cards:
            lines.append(f"[approval card] {card.tool} — {card.status}")
        text = "\n".join(lines)
        print(text)

        assert f"Copilot (bot): {rows[-1].comment_stripped.strip()}" in text
        assert "Should the canary gate the release?" in text
        assert "@copilot can you check the Rollback section" in text
        assert "approval card] update_page — pending" in text
        # The scripted proof is kept beside the other QA artifacts.
        repo_root = Path(__file__).resolve().parents[6]
        proof_dir = repo_root / "docs" / "qa"
        if proof_dir.is_dir():
            proof = (
                "# Copilot in a comment thread — scripted proof (C7)\n"
                f"Page: {page.name}\n"
                'Quote: "ships every Friday at noon" (range anchor, section "Release plan")\n'
                "Mention: @copilot typed in a comment in the thread\n"
                "\n--- thread as text ---\n"
                f"{text}\n"
                "--- end ---\n"
                "The bot reply is authored by the workspace Copilot bot user; the proposed\n"
                "change is a pending approval card inside the thread, never an edit.\n"
            )
            (proof_dir / "copilot-thread-proof.txt").write_text(proof, encoding="utf-8")
