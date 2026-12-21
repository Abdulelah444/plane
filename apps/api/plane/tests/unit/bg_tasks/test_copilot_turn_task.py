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
from plane.db.models import CopilotMessage, CopilotTurn
from plane.utils import ai_copilot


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
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: _Client([[_Chunk([_Choice(_Delta(content="Hello."))])]]))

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