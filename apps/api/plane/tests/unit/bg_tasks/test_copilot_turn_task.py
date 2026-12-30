# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The background copilot turn: runs the loop off the request thread.

Driven with a stub OpenAI stream so the assertions cover the real contract —
events land in the turn's Redis stream, "stop" ends the turn within one chunk,
and the assistant message is persisted by the worker itself.
"""

import json
from types import SimpleNamespace

import pytest

from plane.bgtasks.copilot_turn_task import _run_turn
from plane.db.models import CopilotMessage, CopilotSession, CopilotTurn
from plane.utils import ai_copilot
from plane.utils.copilot_context import context_window_for, estimate_messages_tokens


class FakeRedis:
    def __init__(self):
        self._streams = {}
        self._kv = {}
        self._next = 0

    def xadd(self, key, fields):
        self._next += 1
        entry_id = f"{self._next:012d}-0"
        self._streams.setdefault(key, []).append((entry_id, dict(fields)))
        return entry_id

    def xrange(self, key, min="-", max="+", **kwargs):
        return [entry for entry in self._streams.get(key, []) if self._after(entry[0], str(min))]

    def _after(self, entry_id, min_value):
        if min_value == "-":
            return True
        if min_value.startswith("("):
            return entry_id > min_value[1:]
        return entry_id >= min_value

    def expire(self, key, ttl):
        return True

    def set(self, key, value, ex=None):
        self._kv[key] = value
        return True

    def get(self, key):
        return self._kv.get(key)

    def events(self, turn_id):
        return [json.loads(fields["data"]) for _, fields in self._streams.get(f"copilot:turn:{turn_id}", [])]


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


class _Stream:
    def __init__(self, chunks):
        self._chunks = chunks

    def __iter__(self):
        return iter(self._chunks)


class _ToolCall:
    def __init__(self, index, name, arguments, id="call_1"):
        self.index = index
        self.id = id
        self.function = SimpleNamespace(name=name, arguments=arguments)


class _Completions:
    def __init__(self, rounds):
        self._rounds = rounds
        self.calls = 0

    def create(self, **kwargs):
        # A call carrying no tools is the fallback working-note call (the turn
        # asks for one when the stub model shows no reasoning of its own).
        if not kwargs.get("tools") or self.calls >= len(self._rounds):
            self.calls += 1
            return _Stream([_Chunk([_Choice(_Delta(content="A short note."))])])
        chunks = self._rounds[self.calls]
        self.calls += 1
        return _Stream(chunks)


class _Chat:
    def __init__(self, rounds):
        self.completions = _Completions(rounds)


class _Client:
    def __init__(self, rounds):
        self.chat = _Chat(rounds)


def _provider():
    return SimpleNamespace(api_key="k", base_url="https://x/v1", model="m", label="x", source="user")


def _make_turn(workspace, create_user, kind=CopilotTurn.KIND_PROPOSE, payload=None):
    return CopilotTurn.objects.create(
        workspace=workspace,
        user=create_user,
        kind=kind,
        payload=payload or {"messages": [{"role": "user", "content": "hi"}]},
    )


@pytest.mark.django_db
class TestCopilotTurnTask:
    def test_messages_are_persisted_server_side(self, workspace, create_user, monkeypatch):
        """A finished turn writes its assistant message without any client save."""
        # No reasoning and no tags: the sticky-note text is ASCII-only, because
        # this suite's database is SQL_ASCII and refuses an escaped non-ASCII
        # character in a JSON field.
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: _Client([[_Chunk([_Choice(_Delta(content="Hello."))])]]))
        monkeypatch.setattr(ai_copilot, "ask_working_note", lambda *a, **k: iter(["A short note."]))

        turn = _make_turn(workspace, create_user)
        redis = FakeRedis()

        _run_turn(str(turn.id), redis=redis, provider=_provider(), manage_connections=False)

        turn.refresh_from_db()
        assert turn.status == CopilotTurn.STATUS_DONE
        message = CopilotMessage.objects.get(session=turn.session, role=CopilotMessage.ROLE_ASSISTANT)
        assert message.content == "Hello."
        # The stream captured the text and the terminal event.
        assert any(e["type"] == "text_delta" for e in redis.events(str(turn.id)))
        assert redis.events(str(turn.id))[-1]["type"] == "done"

    def test_proposed_cards_are_persisted_with_the_message(self, workspace, create_user, monkeypatch):
        """A write proposal's card is stored on the assistant message row."""
        rounds = [
            [
                _Chunk(
                    [_Choice(_Delta(tool_calls=[_ToolCall(0, "create_work_item", json.dumps({"name": "New item"}))]))]
                )
            ],
            [_Chunk([_Choice(_Delta(content="Created it."))])],
        ]
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: _Client(rounds))

        turn = _make_turn(workspace, create_user)
        redis = FakeRedis()

        _run_turn(str(turn.id), redis=redis, provider=_provider(), manage_connections=False)

        turn.refresh_from_db()
        message = CopilotMessage.objects.get(session=turn.session, role=CopilotMessage.ROLE_ASSISTANT)
        assert [card["tool"] for card in message.cards] == ["create_work_item"]

    def test_cancel_stops_within_one_chunk(self, workspace, create_user, monkeypatch):
        """A stop flag ends the turn on the next chunk, as ``stopped``."""
        chunks = [_Chunk([_Choice(_Delta(content=f"token-{i} "))]) for i in range(20)]
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: _Client([chunks]))

        turn = _make_turn(workspace, create_user)
        redis = FakeRedis()

        calls = {"n": 0}

        def cancel_check():
            calls["n"] += 1
            return calls["n"] >= 3

        _run_turn(str(turn.id), redis=redis, provider=_provider(), cancel_check=cancel_check, manage_connections=False)

        turn.refresh_from_db()
        assert turn.status == CopilotTurn.STATUS_STOPPED

        events = redis.events(str(turn.id))
        deltas = [e for e in events if e["type"] == "text_delta"]
        # Cancelled after the second chunk; the rest of the 20 never streamed.
        assert [e["text"] for e in deltas] == ["token-0 ", "token-1 "]
        assert events[-2]["type"] == "stopped"
        assert events[-1] == {"type": "done", "proposed": [], "stopped": True}

        # The partial answer is still persisted so a reload keeps it.
        message = CopilotMessage.objects.get(session=turn.session, role=CopilotMessage.ROLE_ASSISTANT)
        assert message.content == "token-0 token-1 "

    def test_events_replay_from_last_event_id(self):
        """The stream itself replays strictly after a Last-Event-ID."""
        from plane.utils.copilot_turn_stream import append_event, read_events_since

        redis = FakeRedis()
        first = append_event(redis, "t", {"type": "text_delta", "text": "a"})
        append_event(redis, "t", {"type": "text_delta", "text": "b"})

        assert [e["text"] for _, e in read_events_since(redis, "t", last_id=first)] == ["b"]


class _SummaryResponse:
    def __init__(self, content):
        self.choices = [SimpleNamespace(message=SimpleNamespace(content=content))]


class _BudgetCompletions:
    """Answers the propose turn (stream) and the summary generation (non-stream)."""

    def __init__(self, state):
        self.state = state

    def create(self, **kwargs):
        if kwargs.get("stream") is False:
            self.state["summary_calls"] += 1
            return _SummaryResponse(self.state["summary_text"])
        self.state["streams"].append(kwargs.get("messages"))
        return _Stream([_Chunk([_Choice(_Delta(content="Done."))])])


class _BudgetClient:
    def __init__(self, state):
        self.chat = SimpleNamespace(completions=_BudgetCompletions(state))


@pytest.mark.django_db
class TestContextBudgeting:
    def test_long_session_stays_under_window_and_summarises(self, workspace, create_user, monkeypatch):
        """A 60-message transcript is folded into a summary and stays under budget."""
        session = CopilotSession.objects.create(workspace=workspace, user=create_user)
        messages = [
            {"role": "user" if i % 2 == 0 else "assistant", "content": f"message {i} " + "x" * 400}
            for i in range(60)
        ]

        state = {"streams": [], "summary_calls": 0, "summary_text": "Earlier: created OWNIT-1 up to OWNIT-50."}
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: _BudgetClient(state))

        provider = SimpleNamespace(
            api_key="k",
            base_url="https://x/v1",
            model="gpt-4o",
            label="x",
            source="user",
            context_window=16_000,
        )
        turn = CopilotTurn.objects.create(
            workspace=workspace,
            user=create_user,
            kind=CopilotTurn.KIND_PROPOSE,
            payload={"messages": messages},
        )
        redis = FakeRedis()

        _run_turn(str(turn.id), redis=redis, provider=provider, manage_connections=False)

        session.refresh_from_db()
        # The worker folded older turns into the running summary, in the background.
        assert session.summary_message_count > 0
        assert session.summary
        assert state["summary_calls"] == 1

        # The model saw the summary, fenced, ahead of the recent verbatim turns.
        conversation = state["streams"][0]
        assert any("<conversation_summary>" in str(message.get("content")) for message in conversation)

        # The conversation (summary + recent turns) stays under the window.
        non_system = [message for message in conversation if message.get("role") != "system"]
        assert estimate_messages_tokens(non_system) <= context_window_for(provider)

    def test_a_12000_character_message_arrives_whole(self, workspace, create_user, monkeypatch):
        """A 12,000-character message is never cut: the model sees its last line."""
        last_line = "THE VERY LAST LINE OF THE PASTE"
        content = "x" * 12_000 + "\n" + last_line

        state = {"streams": [], "summary_calls": 0, "summary_text": ""}
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: _BudgetClient(state))

        provider = SimpleNamespace(
            api_key="k",
            base_url="https://x/v1",
            model="gpt-4o",
            label="x",
            source="user",
            context_window=128_000,
        )
        turn = CopilotTurn.objects.create(
            workspace=workspace,
            user=create_user,
            kind=CopilotTurn.KIND_PROPOSE,
            payload={"messages": [{"role": "user", "content": content}]},
        )
        redis = FakeRedis()

        _run_turn(str(turn.id), redis=redis, provider=provider, manage_connections=False)

        # The model's request carried the whole message, last line included.
        conversation = state["streams"][0]
        user_messages = [m for m in conversation if m.get("role") == "user"]
        joined = "\n".join(str(m.get("content")) for m in user_messages)
        assert last_line in joined
        assert content in joined