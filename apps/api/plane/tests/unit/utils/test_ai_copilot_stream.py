# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Drive propose_turn with a mocked OpenAI stream to surface real errors.

The view wraps the generator in a blanket handler that reports "The copilot
stopped unexpectedly.", which hides the actual exception. These tests run the
generator directly so a tool or streaming bug fails the test with its real
traceback instead of a vapour message.
"""

import json
import re

import pytest

from plane.utils import ai_copilot


class _FakeDelta:
    def __init__(self, content=None, tool_calls=None):
        self.content = content
        self.tool_calls = tool_calls


class _FakeChoice:
    def __init__(self, delta):
        self.delta = delta


class _FakeChunk:
    def __init__(self, choices):
        self.choices = choices


class _FakeStream:
    def __init__(self, chunks):
        self._chunks = chunks

    def __iter__(self):
        return iter(self._chunks)


class _FakeCompletions:
    def __init__(self, rounds):
        # rounds: list of list-of-chunks, one list per model round
        self._rounds = rounds
        self.calls = 0

    def create(self, **kwargs):
        # Past the scripted rounds is the fallback working-note call: answer it
        # with a plain note, never a scripted turn round.
        if self.calls >= len(self._rounds):
            self.calls += 1
            return _FakeStream(_note_round())
        chunks = self._rounds[self.calls]
        self.calls += 1
        return _FakeStream(chunks)


class _FakeChat:
    def __init__(self, rounds):
        self.completions = _FakeCompletions(rounds)


class _FakeClient:
    def __init__(self, rounds):
        self.chat = _FakeChat(rounds)


class _ToolCall:
    def __init__(self, index, id=None, name=None, arguments=None):
        self.index = index
        self.id = id
        self.function = _Fn(name, arguments)


class _Fn:
    def __init__(self, name, arguments):
        self.name = name
        self.arguments = arguments


def _note_round():
    """The fallback working-note call a stub provider gets asked for."""
    return [_FakeChunk([_FakeChoice(_FakeDelta(content="A short note."))])]


class _FakeUser:
    is_authenticated = True


def _provider():
    return _FakeClient_provider()


class _FakeClient_provider:
    pass


def _events(generator):
    return list(generator)


@pytest.mark.unit
class TestProposeTurnToolRound:
    def _run(self, monkeypatch, rounds, tool_result_fn=None):
        """Returns the list of events yielded by propose_turn."""
        fake = _FakeClient(rounds)
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: fake)

        provider = {
            "api_key": "k",
            "base_url": "https://x/v1",
            "model": "m",
            "label": "x",
            "source": "user",
        }
        provider_obj = type("P", (), provider)()

        user = _FakeUser()
        captured_tool_result = {}

        if tool_result_fn:
            monkeypatch.setattr(ai_copilot, "run_read_tool", tool_result_fn)

        for event in ai_copilot.propose_turn(provider_obj, user, "ws", [{"role": "user", "content": "hi"}]):
            captured_tool_result[event.get("type", "")] = event
            yield event

    def test_list_projects_round_trip(self, monkeypatch):
        """Text -> list_projects tool call -> final answer, exactly like the report."""
        chunks_round1 = [
            _FakeChunk([_FakeChoice(_FakeDelta(content="Listing projects"))]),
            _FakeChunk(
                [
                    _FakeChoice(
                        _FakeDelta(
                            tool_calls=[
                                _ToolCall(
                                    0,
                                    id="call_1",
                                    name="list_projects",
                                    arguments="{}",
                                )
                            ]
                        )
                    )
                ]
            ),
        ]
        chunks_round2 = [_FakeChunk([_FakeChoice(_FakeDelta(content="You have one project: Demo."))])]

        seen = {}

        def fake_run_read_tool(user, slug, name, args):
            seen["tool"] = name
            return {"projects": [{"id": "x", "name": "Demo", "identifier": "DEMO"}]}

        fake = _FakeClient([chunks_round1, chunks_round2, _note_round()])
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: fake)
        monkeypatch.setattr(ai_copilot, "run_read_tool", fake_run_read_tool)

        provider_obj = type(
            "P", (), {"api_key": "k", "base_url": "https://x/v1", "model": "m", "label": "x", "source": "user"}
        )()

        events = list(ai_copilot.propose_turn(provider_obj, _FakeUser(), "ws", [{"role": "user", "content": "hi"}]))

        assert seen["tool"] == "list_projects"
        types = [e["type"] for e in events]
        assert "tool_result" in types
        assert types[-1] == "done"

    def test_done_event_carries_the_model_and_provider(self, monkeypatch):
        """The done event names the model (and provider) the turn ran on, so the
        live turn can show the 'Switched to <model>' line without a reload."""
        chunks_round1 = [_FakeChunk([_FakeChoice(_FakeDelta(content="Done."))])]

        fake = _FakeClient([chunks_round1, _note_round()])
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: fake)

        provider_obj = type(
            "P",
            (),
            {
                "api_key": "k",
                "base_url": "https://x/v1",
                "model": "gpt-4o",
                "label": "x",
                "source": "user",
                "provider_id": "p-123",
            },
        )()

        events = list(ai_copilot.propose_turn(provider_obj, _FakeUser(), "ws", [{"role": "user", "content": "hi"}]))

        done = events[-1]
        assert done["type"] == "done"
        assert done["model"] == "gpt-4o"
        assert done["provider_id"] == "p-123"

    def test_streamed_arguments_are_split_and_reassembled(self, monkeypatch):
        """Arguments arrive in fragments; name must not be concatenated wrongly."""
        chunks_round1 = [
            _FakeChunk(
                [
                    _FakeChoice(
                        _FakeDelta(
                            tool_calls=[
                                _ToolCall(0, id="call_1", name="search_work_items", arguments='{"project'),
                            ]
                        )
                    )
                ]
            ),
            _FakeChunk(
                [_FakeChoice(_FakeDelta(tool_calls=[_ToolCall(0, arguments='_id":"p1"}')]))]
            ),
        ]
        chunks_round2 = [_FakeChunk([_FakeChoice(_FakeDelta(content="Found nothing."))])]

        captured = {}

        def fake_run_read_tool(user, slug, name, args):
            captured["args"] = args
            return {"work_items": []}

        fake = _FakeClient([chunks_round1, chunks_round2, _note_round()])
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: fake)
        monkeypatch.setattr(ai_copilot, "run_read_tool", fake_run_read_tool)

        provider_obj = type(
            "P", (), {"api_key": "k", "base_url": "https://x/v1", "model": "m", "label": "x", "source": "user"}
        )()
        list(ai_copilot.propose_turn(provider_obj, _FakeUser(), "ws", [{"role": "user", "content": "hi"}]))

        assert captured["args"] == {"project_id": "p1"}

    def test_an_intent_leads_the_step_line_and_never_reaches_the_tool(self, monkeypatch):
        """A model-written intent names the step; the tool only sees its arguments.

        The intent is schema-only: it rides the tool call's arguments, becomes
        the first half of the ``step`` line (in front of the resolved target),
        and is stripped before the read runs. The wire shape does not change —
        the event is still ``{"type": "step", "text": ...}``.
        """
        arguments = json.dumps({"project_id": "p1", "query": "renewal", "intent": "Checking the renewal terms"})
        chunks_round1 = [
            _FakeChunk(
                [
                    _FakeChoice(
                        _FakeDelta(
                            tool_calls=[_ToolCall(0, id="call_1", name="search_work_items", arguments=arguments)]
                        )
                    )
                ]
            ),
        ]
        chunks_round2 = [_FakeChunk([_FakeChoice(_FakeDelta(content="Found one."))])]

        captured = {}

        def fake_run_read_tool(user, slug, name, args):
            captured["args"] = args
            return {"work_items": []}

        fake = _FakeClient([chunks_round1, chunks_round2, _note_round()])
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: fake)
        monkeypatch.setattr(ai_copilot, "run_read_tool", fake_run_read_tool)

        provider_obj = type(
            "P", (), {"api_key": "k", "base_url": "https://x/v1", "model": "m", "label": "x", "source": "user"}
        )()
        events = list(ai_copilot.propose_turn(provider_obj, _FakeUser(), "ws", [{"role": "user", "content": "hi"}]))

        # The tool never receives a key it did not declare.
        assert captured["args"] == {"project_id": "p1", "query": "renewal"}
        step = next(e for e in events if e["type"] == "step")
        assert set(step) == {"type", "text", "call_id", "tool"}
        # The id lets the panel replace this call's placeholder, not add a line.
        assert step["call_id"] == "call_1"
        # One call is one part: the round budget is not a page count.
        assert ", part " not in step["text"]
        # The target resolves to a human name, never the raw project id.
        assert step["text"].startswith("Checking the renewal terms: ")
        assert "p1" not in step["text"]
        # The result reports the arguments that actually ran, not the intent.
        result = next(e for e in events if e["type"] == "tool_result")
        assert "intent" not in result["arguments"]


    def test_missing_tool_call_id_gets_a_synthetic_one(self, monkeypatch):
        """Ollama/local servers may stream tool calls without an id."""
        chunks_round1 = [
            _FakeChunk(
                [
                    _FakeChoice(
                        _FakeDelta(
                            tool_calls=[_ToolCall(0, id=None, name="list_projects", arguments="{}")]
                        )
                    )
                ]
            ),
        ]
        chunks_round2 = [_FakeChunk([_FakeChoice(_FakeDelta(content="done."))])]

        sent_messages = {}

        class _CapturingCompletions:
            def create(self, **kwargs):
                if "messages" in kwargs:
                    sent_messages["messages"] = kwargs["messages"]
                if not hasattr(self, "_n"):
                    self._n = 0
                rounds = [chunks_round1, chunks_round2, _note_round()]
                chunks = rounds[min(self._n, len(rounds) - 1)]
                self._n += 1
                return _FakeStream(chunks)

        class _CapturingChat:
            def __init__(self):
                self.completions = _CapturingCompletions()

        class _CapturingClient:
            def __init__(self):
                self.chat = _CapturingChat()

        fake = _CapturingClient()
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: fake)
        monkeypatch.setattr(
            ai_copilot,
            "run_read_tool",
            lambda user, slug, name, args: {"projects": []},
        )

        provider_obj = type(
            "P", (), {"api_key": "k", "base_url": "https://x/v1", "model": "m", "label": "x", "source": "user"}
        )()
        list(ai_copilot.propose_turn(provider_obj, _FakeUser(), "ws", [{"role": "user", "content": "hi"}]))

        # The assistant message and the tool message carry a non-empty, matching,
        # unique id (``call_<uuid4 hex>``), never a reused per-turn index.
        assistant = next(m for m in sent_messages["messages"] if m["role"] == "assistant")
        tool_msg = next(m for m in sent_messages["messages"] if m["role"] == "tool")
        call_id = assistant["tool_calls"][0]["id"]
        assert re.fullmatch(r"call_[0-9a-f]{32}", call_id)
        assert tool_msg["tool_call_id"] == call_id

    def test_two_turns_without_ids_get_distinct_synthetic_ids(self, monkeypatch):
        """Two turns from a no-id provider must not reuse the same synthetic id.

        A per-index id (``call_0``) would collide across turns, and the resume
        endpoint's idempotency check would mistake turn 2's approved write for
        turn 1's already-executed duplicate, replaying a stale result.
        """
        chunks_round1 = [
            _FakeChunk(
                [
                    _FakeChoice(
                        _FakeDelta(tool_calls=[_ToolCall(0, id=None, name="create_module", arguments='{"name": "A"}')])
                    )
                ]
            ),
        ]
        chunks_round2 = [_FakeChunk([_FakeChoice(_FakeDelta(content="done."))])]

        ids = []
        for _ in range(2):
            events = list(self._run(monkeypatch, [chunks_round1, chunks_round2]))
            proposed = [e for e in events if e["type"] == "tool_call_proposed"]
            assert len(proposed) == 1
            ids.append(proposed[0]["action"]["id"])

        assert ids[0] != ids[1]
        for call_id in ids:
            assert re.fullmatch(r"call_[0-9a-f]{32}", call_id)

    def test_failing_read_tool_yields_error_not_exception(self, monkeypatch):
        """A tool exception becomes a tool_result error, not a crashed turn."""
        chunks_round1 = [
            _FakeChunk(
                [
                    _FakeChoice(
                        _FakeDelta(tool_calls=[_ToolCall(0, id="call_1", name="list_projects", arguments="{}")])
                    )
                ]
            ),
        ]
        chunks_round2 = [_FakeChunk([_FakeChoice(_FakeDelta(content="Sorry, something went wrong."))])]

        def boom(user, slug, name, args):
            raise RuntimeError("db down")

        fake = _FakeClient([chunks_round1, chunks_round2, _note_round()])
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: fake)
        monkeypatch.setattr(ai_copilot, "run_read_tool", boom)

        provider_obj = type(
            "P", (), {"api_key": "k", "base_url": "https://x/v1", "model": "m", "label": "x", "source": "user"}
        )()
        events = list(ai_copilot.propose_turn(provider_obj, _FakeUser(), "ws", [{"role": "user", "content": "hi"}]))

        tool_result = next(e for e in events if e["type"] == "tool_result")
        assert "failed" in tool_result["result"]["error"]
        assert events[-1]["type"] == "done"

    def test_disabled_read_tool_gets_disabled_message_and_no_data(self, monkeypatch):
        """A model naming a disabled read tool gets the message, never the data.

        A disabled tool is removed from the schema, but a model that names it
        anyway (or holds a stale, cached schema) must not run the read: the turn
        loop re-checks the disabled set and feeds back a plain message, exactly
        like a disabled write.
        """
        chunks_round1 = [
            _FakeChunk(
                [
                    _FakeChoice(
                        _FakeDelta(
                            tool_calls=[
                                _ToolCall(0, id="call_1", name="vault_read_file", arguments='{"path": "secret.txt"}')
                            ]
                        )
                    )
                ]
            ),
        ]
        chunks_round2 = [_FakeChunk([_FakeChoice(_FakeDelta(content="I cannot read that."))])]

        ran = {}

        def record_read(user, slug, name, args):
            ran["name"] = name
            return {"content": "TOP SECRET"}

        fake = _FakeClient([chunks_round1, chunks_round2, _note_round()])
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: fake)
        monkeypatch.setattr(ai_copilot, "run_read_tool", record_read)

        provider_obj = type(
            "P", (), {"api_key": "k", "base_url": "https://x/v1", "model": "m", "label": "x", "source": "user"}
        )()
        events = list(
            ai_copilot.propose_turn(
                provider_obj,
                _FakeUser(),
                "ws",
                [{"role": "user", "content": "hi"}],
                disabled_tools={"vault_read_file"},
            )
        )

        tool_result = next(e for e in events if e["type"] == "tool_result")
        assert tool_result["result"] == {"error": "This tool is disabled in workspace settings."}
        assert tool_result["tool"] == "vault_read_file"
        assert "name" not in ran, "run_read_tool must not execute a disabled tool"
        assert events[-1]["type"] == "done"

    def test_load_tools_adds_an_area_for_the_next_round(self, monkeypatch):
        """load_tools("modules") makes the module tools available next round.

        The first round calls ``load_tools``; the second round calls a module
        tool that was not in the first round's tool list, proving the area was
        added for the rest of the turn.
        """
        chunks_round1 = [
            _FakeChunk(
                [
                    _FakeChoice(
                        _FakeDelta(
                            tool_calls=[_ToolCall(0, id="call_1", name="load_tools", arguments='{"area": "modules"}')]
                        )
                    )
                ]
            ),
        ]
        chunks_round2 = [
            _FakeChunk(
                [
                    _FakeChoice(
                        _FakeDelta(
                            tool_calls=[
                                _ToolCall(0, id="call_2", name="create_module", arguments='{"name": "API"}')
                            ]
                        )
                    )
                ]
            ),
        ]
        chunks_round3 = [_FakeChunk([_FakeChoice(_FakeDelta(content="Created module API."))])]

        sent_tools = []

        class _CapturingCompletions:
            def __init__(self, rounds):
                self._rounds = rounds
                self.calls = 0

            def create(self, **kwargs):
                # A call with no tools is the fallback working note, not a round.
                if not kwargs.get("tools"):
                    return _FakeStream(_note_round())
                sent_tools.append(kwargs.get("tools") or [])
                chunks = self._rounds[self.calls]
                self.calls += 1
                return _FakeStream(chunks)

        class _CapturingChat:
            def __init__(self, rounds):
                self.completions = _CapturingCompletions(rounds)

        class _CapturingClient:
            def __init__(self, rounds):
                self.chat = _CapturingChat(rounds)

        fake = _CapturingClient([chunks_round1, chunks_round2, chunks_round3])
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: fake)
        monkeypatch.setattr(
            ai_copilot,
            "run_read_tool",
            lambda user, slug, name, args: {"area": "modules", "tools": ["create_module"]},
        )

        provider_obj = type(
            "P", (), {"api_key": "k", "base_url": "https://x/v1", "model": "m", "label": "x", "source": "user"}
        )()
        events = list(ai_copilot.propose_turn(provider_obj, _FakeUser(), "ws", [{"role": "user", "content": "hi"}]))

        round1_names = {t["function"]["name"] for t in sent_tools[0]}
        round2_names = {t["function"]["name"] for t in sent_tools[1]}
        assert "load_tools" in round1_names
        assert "create_module" not in round1_names
        assert "create_module" in round2_names
        # The module tool was proposed (a write), proving it was dispatched.
        proposed = [e for e in events if e["type"] == "tool_call_proposed"]
        assert [p["action"]["tool"] for p in proposed] == ["create_module"]
        assert events[-1]["type"] == "done"


@pytest.mark.unit
class TestParallelReads:
    def _provider(self):
        return type(
            "P",
            (),
            {"api_key": "k", "base_url": "https://api.openai.com/v1", "model": "m", "label": "x", "source": "user"},
        )()

    def test_three_reads_run_concurrently_and_keep_order(self, monkeypatch):
        """Three reads in one round overlap in time, yet their results stay in call order.

        A ``threading.Barrier`` only releases when all three reads are in flight
        at once: a sequential run would block one worker forever and blow the
        barrier's timeout, failing the test instead of passing it.
        """
        import threading

        chunks_round1 = [
            _FakeChunk(
                [
                    _FakeChoice(
                        _FakeDelta(
                            tool_calls=[
                                _ToolCall(0, id="call_1", name="list_projects", arguments="{}"),
                                _ToolCall(1, id="call_2", name="get_project_context", arguments='{"project_id": "p"}'),
                                _ToolCall(2, id="call_3", name="search_work_items", arguments='{"project_id": "p"}'),
                            ]
                        )
                    )
                ]
            ),
        ]
        chunks_round2 = [_FakeChunk([_FakeChoice(_FakeDelta(content="Done."))])]

        barrier = threading.Barrier(3)

        def fake_run_read_tool(user, slug, name, args):
            barrier.wait(timeout=5)
            return {"tool": name}

        fake = _FakeClient([chunks_round1, chunks_round2, _note_round()])
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: fake)
        monkeypatch.setattr(ai_copilot, "run_read_tool", fake_run_read_tool)

        events = list(ai_copilot.propose_turn(self._provider(), _FakeUser(), "ws", [{"role": "user", "content": "hi"}]))

        results = [e for e in events if e["type"] == "tool_result"]
        assert [r["tool"] for r in results] == ["list_projects", "get_project_context", "search_work_items"]
        assert [r["id"] for r in results] == ["call_1", "call_2", "call_3"]
        assert events[-1]["type"] == "done"

    def test_malformed_json_arguments_yield_a_parse_error(self, monkeypatch):
        """A tool call with invalid JSON is a parse error, not a silent ``{}`` run."""
        chunks_round1 = [
            _FakeChunk(
                [
                    _FakeChoice(
                        _FakeDelta(
                            tool_calls=[
                                _ToolCall(
                                    0,
                                    id="call_1",
                                    name="search_work_items",
                                    arguments='{"project_id": p, "query": "x"}',
                                )
                            ]
                        )
                    )
                ]
            ),
        ]
        chunks_round2 = [_FakeChunk([_FakeChoice(_FakeDelta(content="Done."))])]

        ran = {}

        def record_read(user, slug, name, args):
            ran["name"] = name
            return {"work_items": []}

        fake = _FakeClient([chunks_round1, chunks_round2, _note_round()])
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: fake)
        monkeypatch.setattr(ai_copilot, "run_read_tool", record_read)

        events = list(ai_copilot.propose_turn(self._provider(), _FakeUser(), "ws", [{"role": "user", "content": "hi"}]))

        tool_result = next(e for e in events if e["type"] == "tool_result")
        assert "Malformed JSON arguments" in tool_result["result"]["error"]
        assert "name" not in ran, "a malformed-argument call must not run the tool"
        assert events[-1]["type"] == "done"

    def test_malformed_json_on_a_write_is_a_parse_error_too(self, monkeypatch):
        """Ungrammatical arguments on a write become a parse error, never a bad card."""
        chunks_round1 = [
            _FakeChunk(
                [
                    _FakeChoice(
                        _FakeDelta(
                            tool_calls=[
                                _ToolCall(0, id="call_1", name="create_work_item", arguments='{"name": broken}')
                            ]
                        )
                    )
                ]
            ),
        ]
        chunks_round2 = [_FakeChunk([_FakeChoice(_FakeDelta(content="Done."))])]

        fake = _FakeClient([chunks_round1, chunks_round2, _note_round()])
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: fake)

        events = list(ai_copilot.propose_turn(self._provider(), _FakeUser(), "ws", [{"role": "user", "content": "hi"}]))

        tool_result = next(e for e in events if e["type"] == "tool_result")
        assert "Malformed JSON arguments" in tool_result["result"]["error"]
        assert not [e for e in events if e["type"] == "tool_call_proposed"]
        assert events[-1]["type"] == "done"

    def test_unknown_tool_suggests_the_closest_valid_name(self, monkeypatch):
        """An unknown tool name tells the model the nearest real tool, not just 'Unknown tool.'."""
        chunks_round1 = [
            _FakeChunk(
                [
                    _FakeChoice(
                        _FakeDelta(tool_calls=[_ToolCall(0, id="call_1", name="search_work_item", arguments="{}")])
                    )
                ]
            ),
        ]
        chunks_round2 = [_FakeChunk([_FakeChoice(_FakeDelta(content="Done."))])]

        sent_messages = {}

        class Completions:
            def create(self, **kwargs):
                sent_messages["messages"] = kwargs["messages"]
                if not hasattr(self, "_n"):
                    self._n = 0
                self._n += 1
                return _FakeStream([chunks_round1, chunks_round2][self._n - 1])

        class Chat:
            def __init__(self):
                self.completions = Completions()

        class Client:
            def __init__(self):
                self.chat = Chat()

        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: Client())

        list(ai_copilot.propose_turn(self._provider(), _FakeUser(), "ws", [{"role": "user", "content": "hi"}]))

        tool_msg = next(m for m in sent_messages["messages"] if m["role"] == "tool")
        assert "search_work_items" in tool_msg["content"]


@pytest.mark.unit
class TestReadMemoryInjection:
    def test_memory_is_injected_into_a_fenced_user_message(self, monkeypatch):
        """A follow-up turn replays prior reads as fenced user data, never system instructions."""
        captured = {}

        class Completions:
            def create(self, **kwargs):
                captured["messages"] = kwargs["messages"]
                return _FakeStream([_FakeChunk([_FakeChoice(_FakeDelta(content="Remembered."))])])

        class Chat:
            def __init__(self):
                self.completions = Completions()

        class Client:
            def __init__(self):
                self.chat = Chat()

        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: Client())

        provider_obj = type(
            "P", (), {"api_key": "k", "base_url": "https://x/v1", "model": "m", "label": "x", "source": "user"}
        )()

        memory = [
            {
                "identifier": "OWNIT-8",
                "name": "Plan",
                "outline": [
                    {"id": "h1", "name": "Tasks", "size": 0, "empty": True},
                    {"id": "h2", "name": "Tasks", "size": 120, "empty": False},
                ],
                "text": "- One\n- Two\n- Three",
            }
        ]

        list(
            ai_copilot.propose_turn(
                provider_obj,
                _FakeUser(),
                "ws",
                [{"role": "user", "content": "first 3 tasks?"}],
                memory=memory,
            )
        )

        system = next(m for m in captured["messages"] if m["role"] == "system")
        # Memory is DATA — it must not reach the system prompt.
        assert "OWNIT-8" not in system["content"]
        data = next(m for m in captured["messages"] if m["role"] == "user" and "<memory>" in m["content"])
        assert "<memory>" in data["content"]
        assert "OWNIT-8" in data["content"]
        assert "h1" in data["content"]
        assert "- One" in data["content"]
        assert "empty" in data["content"]


@pytest.mark.unit
class TestSystemPromptPromptCaching:
    def test_system_prompt_is_identical_across_different_context(self, monkeypatch):
        """Two turns with different context share one byte-identical system prompt.

        Only the fenced user message differs, so the provider can cache the
        system prompt (prep for prompt caching).
        """
        captured = []

        class Completions:
            def create(self, **kwargs):
                captured.append(kwargs["messages"])
                return _FakeStream([_FakeChunk([_FakeChoice(_FakeDelta(content="Done."))])])

        class Chat:
            def __init__(self):
                self.completions = Completions()

        class Client:
            def __init__(self):
                self.chat = Chat()

        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: Client())

        provider_obj = type(
            "P", (), {"api_key": "k", "base_url": "https://x/v1", "model": "m", "label": "x", "source": "user"}
        )()

        contexts = [
            None,
            {
                "screen": [
                    {"type": "work_item", "id": "wi-1", "title": "Fix login", "summary": {"identifier": "OWNIT-12"}}
                ]
            },
            {"screen": [{"type": "project", "id": "p-1", "title": "Ownit", "summary": {"identifier": "OWNIT"}}]},
        ]
        for context in contexts:
            list(
                ai_copilot.propose_turn(
                    provider_obj, _FakeUser(), "ws", [{"role": "user", "content": "hi"}], context=context
                )
            )

        systems = [next(m for m in msgs if m["role"] == "system")["content"] for msgs in captured]
        assert len(set(systems)) == 1

    def test_context_message_is_appended_last(self, monkeypatch):
        """The volatile context message comes after the conversation, not before it.

        Prompt caching reuses the fixed prefix — system prompt, tools and
        conversation — and only re-reads the trailing context message. If the
        context were injected before the conversation, every turn would shift the
        whole conversation and the cache would never hit.
        """
        captured = {}

        class Completions:
            def create(self, **kwargs):
                # The turn's first call is the one whose messages matter; a
                # later fallback-note call must not overwrite them.
                captured.setdefault("messages", kwargs["messages"])
                return _FakeStream([_FakeChunk([_FakeChoice(_FakeDelta(content="Done."))])])

        class Chat:
            def __init__(self):
                self.completions = Completions()

        class Client:
            def __init__(self):
                self.chat = Chat()

        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: Client())

        provider_obj = type(
            "P", (), {"api_key": "k", "base_url": "https://x/v1", "model": "m", "label": "x", "source": "user"}
        )()

        list(
            ai_copilot.propose_turn(
                provider_obj,
                _FakeUser(),
                "ws",
                [{"role": "user", "content": "hi"}],
                context={"screen": [{"type": "work_item", "id": "wi-1", "title": "Fix login"}]},
            )
        )

        messages = captured["messages"]
        # The user's real message comes before the fenced context message.
        user_indexes = [i for i, m in enumerate(messages) if m["role"] == "user"]
        assert len(user_indexes) == 2
        real_user, context_user = user_indexes
        assert messages[real_user]["content"] == "hi"
        assert "<screen_context>" in messages[context_user]["content"]
        assert real_user < context_user

    def test_core_prefix_is_identical_across_different_context(self):
        """The core prefix is byte-identical whether or not a project is on screen.

        Area tools are appended after the core prefix based on what is on screen,
        so the core prefix stays stable and can be prompt-cached; only the
        trailing area groups change with context.
        """
        no_context = ai_copilot.tool_schemas()
        with_project = ai_copilot.tool_schemas(context={"project": {"id": "p"}})
        with_screen = ai_copilot.tool_schemas(context={"screen": [{"type": "project", "id": "p"}]})
        core_len = len(ai_copilot._general_tool_schemas()) + len(ai_copilot.CORE_TOOL_ORDER) + 1
        assert no_context[:core_len] == with_project[:core_len]
        assert no_context[:core_len] == with_screen[:core_len]
        # A project on screen appends the projects area after the core prefix.
        assert len(with_screen) > len(no_context)


@pytest.mark.unit
class TestAnthropicPromptCaching:
    def _provider(self, base_url="https://openrouter.ai/api/v1", model="anthropic/claude-sonnet-4"):
        return type(
            "P", (), {"api_key": "k", "base_url": base_url, "model": model, "label": "x", "source": "user"}
        )()

    def test_detects_anthropic_via_openrouter(self):
        assert ai_copilot._uses_anthropic_prompt_caching(self._provider())
        assert ai_copilot._uses_anthropic_prompt_caching(
            self._provider(model="anthropic/claude-3.5-sonnet")
        )
        # A non-Anthropic model on OpenRouter, or Anthropic elsewhere, is not tagged.
        assert not ai_copilot._uses_anthropic_prompt_caching(self._provider(model="openai/gpt-4o"))
        assert not ai_copilot._uses_anthropic_prompt_caching(
            self._provider(base_url="https://api.anthropic.com/v1", model="claude-sonnet-4")
        )
        assert not ai_copilot._uses_anthropic_prompt_caching(
            self._provider(base_url="https://api.openai.com/v1", model="anthropic/claude-sonnet-4")
        )

    def test_breakpoints_mark_system_and_last_stable_message(self):
        conversation = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "first"},
            {"role": "assistant", "content": "second"},
        ]
        ai_copilot._apply_cache_breakpoints(conversation, self._provider())
        assert conversation[0]["cache_control"] == {"type": "ephemeral"}
        assert conversation[-1]["cache_control"] == {"type": "ephemeral"}
        assert "cache_control" not in conversation[1]

    def test_breakpoints_are_a_noop_for_other_providers(self):
        conversation = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}]
        ai_copilot._apply_cache_breakpoints(conversation, self._provider(model="openai/gpt-4o"))
        assert all("cache_control" not in m for m in conversation)

    def test_single_message_marks_only_system(self):
        conversation = [{"role": "system", "content": "sys"}]
        ai_copilot._apply_cache_breakpoints(conversation, self._provider())
        assert conversation[0]["cache_control"] == {"type": "ephemeral"}

    def test_propose_turn_emits_breakpoints_for_anthropic(self, monkeypatch):
        """An Anthropic-via-OpenRouter turn sends cache_control on the stable prefix."""
        captured = {}

        class Completions:
            def create(self, **kwargs):
                # The turn's first call is the one whose messages matter; a
                # later fallback-note call must not overwrite them.
                captured.setdefault("messages", kwargs["messages"])
                return _FakeStream([_FakeChunk([_FakeChoice(_FakeDelta(content="Done."))])])

        class Chat:
            def __init__(self):
                self.completions = Completions()

        class Client:
            def __init__(self):
                self.chat = Chat()

        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: Client())

        list(
            ai_copilot.propose_turn(
                self._provider(),
                _FakeUser(),
                "ws",
                [{"role": "user", "content": "hi"}],
                context={"screen": [{"type": "work_item", "id": "wi-1", "title": "Fix login"}]},
            )
        )

        messages = captured["messages"]
        assert messages[0]["cache_control"] == {"type": "ephemeral"}
        # The last stable message (the user's "hi") is marked; the trailing
        # context message is not.
        assert messages[1]["cache_control"] == {"type": "ephemeral"}
        assert "cache_control" not in messages[-1]


@pytest.mark.contract
class TestRealReadToolsAgainstDb:
    @pytest.mark.django_db
    def test_list_projects_real_db(self, workspace, create_user):
        from plane.db.models import Project, ProjectMember
        from plane.utils.ai_copilot import run_read_tool

        project = Project.objects.create(name="Demo", identifier="DEMO", workspace=workspace)
        ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)

        result = run_read_tool(create_user, workspace.slug, "list_projects", {})

        assert [p["identifier"] for p in result["projects"]] == ["DEMO"]

    @pytest.mark.django_db
    def test_list_projects_no_projects(self, workspace, create_user):
        from plane.utils.ai_copilot import run_read_tool

        result = run_read_tool(create_user, workspace.slug, "list_projects", {})

        assert result["projects"] == []
        assert result["count"] == 0
        assert result["truncated"] is False


@pytest.mark.contract
class TestToolArgsWithIdentifier:
    @pytest.mark.django_db
    def test_get_project_context_with_identifier_not_uuid(self, workspace, create_user):
        """Models often pass the project identifier (OWNIT) instead of the UUID."""
        from plane.db.models import Project, ProjectMember
        from plane.utils.ai_copilot import run_read_tool

        project = Project.objects.create(name="Ownit", identifier="OWNIT", workspace=workspace)
        ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)

        result = run_read_tool(create_user, workspace.slug, "get_project_context", {"project_id": "OWNIT"})

        # Should resolve the identifier, not crash on a UUID parse.
        assert result["project"]["identifier"] == "OWNIT"

    @pytest.mark.django_db
    def test_search_work_items_with_identifier_not_uuid(self, workspace, create_user):
        from plane.db.models import Project, ProjectMember
        from plane.utils.ai_copilot import run_read_tool

        project = Project.objects.create(name="Ownit", identifier="OWNIT", workspace=workspace)
        ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)

        result = run_read_tool(create_user, workspace.slug, "search_work_items", {"project_id": "OWNIT"})

        assert result.get("work_items") == []

    @pytest.mark.django_db
    def test_bad_project_id_does_not_raise(self, workspace, create_user):
        """A malformed id must become an error, not a ValidationError crash."""
        from plane.utils.ai_copilot import run_read_tool

        result = run_read_tool(create_user, workspace.slug, "get_project_context", {"project_id": "not-an-id"})

        assert "error" in result


@pytest.mark.contract
class TestIssueIdentifierNotAField:
    @pytest.mark.django_db
    def test_search_work_items_returns_identifier(self, workspace, create_user):
        """The crash: Issue has no `identifier` field, only project + sequence."""
        from plane.db.models import Issue, Project, ProjectMember, State, StateGroup
        from plane.utils.ai_copilot import run_read_tool

        project = Project.objects.create(name="Ownit", identifier="OWNIT", workspace=workspace)
        ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
        state = State.objects.create(project=project, name="Backlog", group=StateGroup.BACKLOG.value, color="#000000")
        issue = Issue.objects.create(project=project, workspace=workspace, name="Test item", state=state)
        issue.sequence_id = 1
        issue.save(update_fields=["sequence_id"])

        result = run_read_tool(create_user, workspace.slug, "search_work_items", {"project_id": str(project.id)})

        assert result["work_items"] == [
            {
                "id": str(issue.id),
                "identifier": "OWNIT-1",
                "name": "Test item",
                "priority": "none",
                "state": "Backlog",
            }
        ]

    @pytest.mark.django_db
    def test_get_work_item_resolves_by_identifier_and_uuid(self, workspace, create_user):
        from plane.db.models import Issue, Project, ProjectMember, State, StateGroup
        from plane.utils.ai_copilot import run_read_tool

        project = Project.objects.create(name="Ownit", identifier="OWNIT", workspace=workspace)
        ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
        state = State.objects.create(project=project, name="Backlog", group=StateGroup.BACKLOG.value, color="#000000")
        issue = Issue.objects.create(project=project, workspace=workspace, name="Test", state=state)
        # save() recomputes the sequence on create, so set it after.
        issue.sequence_id = 12
        issue.save(update_fields=["sequence_id"])

        by_identifier = run_read_tool(
            create_user, workspace.slug, "get_work_item", {"project_id": str(project.id), "identifier": "OWNIT-12"}
        )
        by_uuid = run_read_tool(
            create_user, workspace.slug, "get_work_item", {"project_id": str(project.id), "identifier": str(issue.id)}
        )

        assert by_identifier["identifier"] == "OWNIT-12"
        assert by_uuid["id"] == str(issue.id)

    @pytest.mark.django_db
    def test_get_project_context_with_states_and_modules(self, workspace, create_user):
        from plane.db.models import Module, Project, ProjectMember, State, StateGroup
        from plane.utils.ai_copilot import run_read_tool

        project = Project.objects.create(name="Ownit", identifier="OWNIT", workspace=workspace)
        ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
        State.objects.create(project=project, name="Backlog", group=StateGroup.BACKLOG.value, color="#000000")
        Module.objects.create(project=project, workspace=workspace, name="API")

        result = run_read_tool(
            create_user, workspace.slug, "get_project_context", {"project_id": "OWNIT"}
        )

        assert result["project"]["identifier"] == "OWNIT"
        assert result["states"][0]["name"] == "Backlog"
        assert result["modules"][0]["name"] == "API"

    @pytest.mark.django_db
    def test_get_project_context_lists_project_members_and_labels(self, workspace, create_user):
        """Members are the project's (id, name, email), labels are (id, name) —
        and a workspace member who is *not* in the project stays out, so the
        write path can resolve every member reference it is handed."""
        from uuid import uuid4

        from plane.db.models import Label, Project, ProjectMember, User, WorkspaceMember
        from plane.utils.ai_copilot import run_read_tool

        project = Project.objects.create(name="Ownit", identifier="OWNIT", workspace=workspace)
        ProjectMember.objects.create(workspace=workspace, project=project, member=create_user, role=20, is_active=True)
        outsider = User.objects.create(
            email="outsider@example.com", username=f"outsider-{uuid4().hex[:6]}", display_name="Outsider"
        )
        WorkspaceMember.objects.create(workspace=workspace, member=outsider, role=5, is_active=True)
        Label.objects.create(name="Bug", project=project, workspace=workspace, color="#f00")

        result = run_read_tool(
            create_user, workspace.slug, "get_project_context", {"project_id": "OWNIT"}
        )

        assert result["members"] == [
            {"id": str(create_user.id), "name": create_user.display_name, "email": create_user.email}
        ]
        assert [lbl["name"] for lbl in result["labels"]] == ["Bug"]
        assert all(set(lbl) == {"id", "name"} for lbl in result["labels"])
        assert [m for m in result["members"] if m["email"] == "outsider@example.com"] == []


@pytest.mark.unit
class TestResumeTurn:
    def _provider(self):
        return type(
            "P",
            (),
            {"api_key": "k", "base_url": "https://x/v1", "model": "m", "label": "x", "source": "user"},
        )()

    def _run(self, monkeypatch, rounds, turn, decision, messages=None):
        fake = _FakeClient(rounds)
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: fake)
        base = messages or [{"role": "user", "content": "create a module and a few items"}]
        events = list(
            ai_copilot.resume_turn(
                self._provider(),
                _FakeUser(),
                "ws",
                base,
                turn=turn,
                decision=decision,
            )
        )
        return fake, events

    def test_approved_write_result_reaches_model_and_streams_text(self, monkeypatch):
        """The executed result is a tool message the model sees; final text streams."""
        chunks_final = [
            _FakeChunk(
                [_FakeChoice(_FakeDelta(content="Created module Test Module with 4 items: OWNIT-1, OWNIT-2."))]
            )
        ]

        turn = {
            "content": "Card to approve:",
            "actions": [
                {
                    "id": "call_1",
                    "tool": "create_module",
                    "arguments": {"project_id": "OWNIT", "name": "Test Module", "items": []},
                }
            ],
            "tool_results": [],
        }
        decision = {
            "outcomes": [
                {
                    "id": "call_1",
                    "approved": True,
                    "result": {"id": "mod-1", "name": "Test Module", "created_items": []},
                }
            ],
        }

        fake, events = self._run(monkeypatch, [chunks_final], turn, decision)

        # The model was handed the executed result in a tool message. (The
        # fallback working note is a second, display-only call.)
        sent = fake.chat.completions
        assert sent.calls == 2
        types = [e["type"] for e in events]
        assert "text_delta" in types
        assert types[-1] == "done"

    def test_the_continued_assistant_message_is_not_duplicated(self, monkeypatch):
        """The trailing assistant text is merged into the tool-call message once."""
        chunks_final = [_FakeChunk([_FakeChoice(_FakeDelta(content="Done."))])]

        turn = {
            "content": "Card to approve:",
            "actions": [
                {"id": "call_1", "tool": "create_module", "arguments": {"name": "X"}}
            ],
            "tool_results": [],
        }
        decision = {"outcomes": [{"id": "call_1", "approved": True, "result": {"id": "m"}}]}

        captured = {}

        class Completions:
            def create(self, **kwargs):
                captured["messages"] = kwargs["messages"]
                if not hasattr(self, "_n"):
                    self._n = 0
                self._n += 1
                return _FakeStream(chunks_final)

        class Chat:
            def __init__(self):
                self.completions = Completions()

        class Client:
            def __init__(self):
                self.chat = Chat()

        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: Client())

        list(
            ai_copilot.resume_turn(
                self._provider(),
                _FakeUser(),
                "ws",
                [
                    {"role": "user", "content": "create a module"},
                    {"role": "assistant", "content": "Card to approve:"},
                ],
                turn=turn,
                decision=decision,
            )
        )

        assistant_messages = [m for m in captured["messages"] if m["role"] == "assistant"]
        # Exactly one assistant message carries the tool call; no bare duplicate.
        assert len(assistant_messages) == 1
        assert assistant_messages[0]["tool_calls"][0]["id"] == "call_1"

    def test_rejection_note_reaches_model_as_tool_content(self, monkeypatch):
        chunks_final = [_FakeChunk([_FakeChoice(_FakeDelta(content="Understood, I won't create that."))])]

        turn = {
            "content": "Card to approve:",
            "actions": [
                {"id": "call_1", "tool": "create_module", "arguments": {"name": "X"}}
            ],
            "tool_results": [],
        }
        decision = {"outcomes": [{"id": "call_1", "rejected": True, "note": "too many items"}]}

        captured = {}

        class Completions:
            def create(self, **kwargs):
                captured["messages"] = kwargs["messages"]
                return _FakeStream(chunks_final)

        class Chat:
            def __init__(self):
                self.completions = Completions()

        class Client:
            def __init__(self):
                self.chat = Chat()

        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: Client())

        list(
            ai_copilot.resume_turn(
                self._provider(),
                _FakeUser(),
                "ws",
                [{"role": "user", "content": "create a module"}],
                turn=turn,
                decision=decision,
            )
        )

        tool_msg = next(m for m in captured["messages"] if m["role"] == "tool")
        assert "The user rejected this change." in tool_msg["content"]
        assert "too many items" in tool_msg["content"]

    def test_skipped_outcome_reaches_model_as_skipped_content(self, monkeypatch):
        """An un-applied write becomes "Skipped by the user.", never a retried failure."""
        chunks_final = [_FakeChunk([_FakeChoice(_FakeDelta(content="Done."))])]

        turn = {
            "content": "Card to approve:",
            "actions": [
                {"id": "call_1", "tool": "create_module", "arguments": {"name": "Keep"}},
                {"id": "call_2", "tool": "create_work_item", "arguments": {"name": "Pass over"}},
            ],
            "tool_results": [],
        }
        decision = {
            "outcomes": [
                {"id": "call_1", "approved": True, "result": {"id": "mod-1"}},
                {"id": "call_2", "skipped": True},
            ]
        }

        captured = {}

        class Completions:
            def create(self, **kwargs):
                captured["messages"] = kwargs["messages"]

                return _FakeStream(chunks_final)

        class Chat:
            def __init__(self):
                self.completions = Completions()

        class Client:
            def __init__(self):
                self.chat = Chat()

        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: Client())

        list(
            ai_copilot.resume_turn(
                self._provider(),
                _FakeUser(),
                "ws",
                [{"role": "user", "content": "create some things"}],
                turn=turn,
                decision=decision,
            )
        )

        tool_messages = [m for m in captured["messages"] if m["role"] == "tool"]
        by_id = {m["tool_call_id"]: m["content"] for m in tool_messages}
        assert "<tool_result>" in by_id["call_1"]
        assert by_id["call_2"] == "Skipped by the user."

    def test_expired_outcome_reaches_model_as_expired_content(self, monkeypatch):
        """A card that expired before the user answered is reported as expired, not skipped."""
        chunks_final = [_FakeChunk([_FakeChoice(_FakeDelta(content="Done."))])]

        turn = {
            "content": "Card to approve:",
            "actions": [
                {"id": "call_1", "tool": "create_module", "arguments": {"name": "Stale"}},
            ],
            "tool_results": [],
        }
        decision = {"outcomes": [{"id": "call_1", "expired": True}]}

        captured = {}

        class Completions:
            def create(self, **kwargs):
                captured["messages"] = kwargs["messages"]

                return _FakeStream(chunks_final)

        class Chat:
            def __init__(self):
                self.completions = Completions()

        class Client:
            def __init__(self):
                self.chat = Chat()

        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: Client())

        list(
            ai_copilot.resume_turn(
                self._provider(),
                _FakeUser(),
                "ws",
                [{"role": "user", "content": "create a module"}],
                turn=turn,
                decision=decision,
            )
        )

        tool_msg = next(m for m in captured["messages"] if m["role"] == "tool")
        assert tool_msg["content"] == "This proposal expired before the user answered."

    def test_outcome_arguments_override_are_what_the_model_sees(self, monkeypatch):
        """The executed arguments ride in the outcome, faithfully reconstructed."""
        chunks_final = [_FakeChunk([_FakeChoice(_FakeDelta(content="Created."))])]
        send_arguments = {}

        class Completions:
            def create(self, **kwargs):
                send_arguments["messages"] = kwargs["messages"]

                return _FakeStream(chunks_final)

        class Chat:
            def __init__(self):
                self.completions = Completions()

        class Client:
            def __init__(self):
                self.chat = Chat()

        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: Client())

        turn = {
            "content": "Card:",
            "actions": [
                {"id": "call_1", "tool": "create_work_items", "arguments": {"items": [{"name": "A"}]}}
            ],
            "tool_results": [],
        }
        decision = {
            "outcomes": [
                {
                    "id": "call_1",
                    "approved": True,
                    "arguments": {"items": [{"name": "Edited title"}]},
                    "result": {"created": [{"identifier": "OWNIT-1"}]},
                }
            ]
        }
        list(
            ai_copilot.resume_turn(
                self._provider(),
                _FakeUser(),
                "ws",
                [{"role": "user", "content": "make items"}],
                turn=turn,
                decision=decision,
            )
        )

        assistant = next(m for m in send_arguments["messages"] if m["role"] == "assistant" and m.get("tool_calls"))
        call = assistant["tool_calls"][0]
        assert "Edited title" in call["function"]["arguments"]

    def test_no_tool_calls_reconstructs_empty(self, monkeypatch):
        chunks_final = [_FakeChunk([_FakeChoice(_FakeDelta(content="Okay."))])]
        fake, events = self._run(monkeypatch, [chunks_final], {}, {"outcomes": []})
        assert events[-1]["type"] == "done"

    def test_resume_emits_step_events_for_read_tools(self, monkeypatch):
        """A read tool in the continued turn emits a step event, like propose_turn."""
        chunks_round1 = [
            _FakeChunk(
                [
                    _FakeChoice(
                        _FakeDelta(
                            tool_calls=[_ToolCall(0, id="call_2", name="list_projects", arguments="{}")]
                        )
                    )
                ]
            ),
        ]
        chunks_round2 = [_FakeChunk([_FakeChoice(_FakeDelta(content="One project: Demo."))])]

        fake = _FakeClient([chunks_round1, chunks_round2, _note_round()])
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: fake)
        monkeypatch.setattr(
            ai_copilot,
            "run_read_tool",
            lambda user, slug, name, args: {"projects": [{"id": "x", "name": "Demo", "identifier": "DEMO"}]},
        )

        turn = {
            "content": "Card to approve:",
            "actions": [
                {"id": "call_1", "tool": "create_module", "arguments": {"name": "X"}}
            ],
            "tool_results": [],
        }
        decision = {"outcomes": [{"id": "call_1", "approved": True, "result": {"id": "m"}}]}

        events = list(
            ai_copilot.resume_turn(
                self._provider(),
                _FakeUser(),
                "ws",
                [{"role": "user", "content": "create a module"}],
                turn=turn,
                decision=decision,
            )
        )

        steps = [e for e in events if e["type"] == "step"]
        assert steps, "resume_turn must emit step events for read tools"
        assert steps[0]["text"] == "Listing projects"
        assert events[-1]["type"] == "done"

    def test_resume_emits_budget_exhausted_when_steps_run_out(self, monkeypatch):
        """A continued turn that never finishes emits budget_exhausted, like propose_turn."""
        # A read tool every round keeps the loop going without proposing, so the
        # step budget is the only thing that ends the turn.
        read_round = [
            _FakeChunk(
                [
                    _FakeChoice(
                        _FakeDelta(tool_calls=[_ToolCall(0, id="call_r", name="list_projects", arguments="{}")])
                    )
                ]
            ),
        ]

        class _EndlessCompletions:
            def __init__(self):
                self.calls = 0

            def create(self, **kwargs):
                self.calls += 1
                return _FakeStream(read_round)

        class _EndlessChat:
            def __init__(self):
                self.completions = _EndlessCompletions()

        class _EndlessClient:
            def __init__(self):
                self.chat = _EndlessChat()

        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: _EndlessClient())
        monkeypatch.setattr(ai_copilot, "MAX_TOOL_ROUNDS", 3)
        monkeypatch.setattr(
            ai_copilot,
            "run_read_tool",
            lambda user, slug, name, args: {"projects": []},
        )

        events = list(
            ai_copilot.resume_turn(
                self._provider(),
                _FakeUser(),
                "ws",
                [{"role": "user", "content": "create a module"}],
                turn={},
                decision={"outcomes": []},
            )
        )

        types = [e["type"] for e in events]
        assert "budget_exhausted" in types, "resume_turn must emit budget_exhausted when the budget runs out"
        assert types[-1] == "done"


@pytest.mark.unit
class TestProposalPrecheck:
    """:func:`_proposal_problem` must stop an approval card that would do nothing.

    The checks live at proposal time so the user never sees a "(no fields)" or
    otherwise-guaranteed-to-fail card: the rejected call becomes a ``tool_result``
    error and the model corrects itself within the same turn.
    """

    def _propose(self, monkeypatch, rounds):
        # A stub with no reasoning and no inline tags makes the turn ask for a
        # working note (the ``fallback`` thinking source); that call is the last
        # round here, so these round-trip tests need no note of their own.
        fake = _FakeClient([*rounds, _note_round()])
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: fake)
        provider_obj = type(
            "P", (), {"api_key": "k", "base_url": "https://x/v1", "model": "m", "label": "x", "source": "user"}
        )()
        events = list(ai_copilot.propose_turn(provider_obj, _FakeUser(), "ws", [{"role": "user", "content": "hi"}]))
        return events

    @staticmethod
    def _tool_call(index, id, name, args):
        return _ToolCall(index, id=id, name=name, arguments=json.dumps(args))

    def test_no_field_bulk_update_is_rejected_then_corrected(self, monkeypatch):
        """A fieldless update_work_items becomes an error, then a real one proposes."""
        chunks_round1 = [
            _FakeChunk(
                [
                    _FakeChoice(
                        _FakeDelta(
                            tool_calls=[
                                self._tool_call(
                                    0,
                                    "call_1",
                                    "update_work_items",
                                    {"project_id": "p", "identifiers": ["L-1"]},
                                )
                            ]
                        )
                    )
                ]
            ),
        ]
        chunks_round2 = [
            _FakeChunk(
                [
                    _FakeChoice(
                        _FakeDelta(
                            tool_calls=[
                                self._tool_call(
                                    0,
                                    "call_2",
                                    "update_work_items",
                                    {"project_id": "p", "identifiers": ["L-1"], "priority": "high"},
                                )
                            ]
                        )
                    )
                ]
            ),
        ]

        events = self._propose(monkeypatch, [chunks_round1, chunks_round2])

        results = [e for e in events if e["type"] == "tool_result"]
        assert len(results) == 1
        assert results[0]["id"] == "call_1"
        assert "Nothing to change" in results[0]["result"]["error"]

        proposed = [e for e in events if e["type"] == "tool_call_proposed"]
        assert [p["action"]["id"] for p in proposed] == ["call_2"]
        assert events[-1]["type"] == "done"
        assert [a["id"] for a in events[-1]["proposed"]] == ["call_2"]

    def test_work_item_with_only_target_is_rejected(self, monkeypatch):
        """update_work_item with just project_id + identifier proposes nothing."""
        chunks_round1 = [
            _FakeChunk(
                [
                    _FakeChoice(
                        _FakeDelta(
                            tool_calls=[
                                self._tool_call(
                                    0,
                                    "call_1",
                                    "update_work_item",
                                    {"project_id": "p", "identifier": "L-1"},
                                )
                            ]
                        )
                    )
                ]
            ),
        ]
        chunks_round2 = [
            _FakeChunk(
                [
                    _FakeChoice(
                        _FakeDelta(
                            tool_calls=[
                                self._tool_call(
                                    0,
                                    "call_2",
                                    "update_work_item",
                                    {"project_id": "p", "identifier": "L-1", "name": "Renamed"},
                                )
                            ]
                        )
                    )
                ]
            ),
        ]

        events = self._propose(monkeypatch, [chunks_round1, chunks_round2])

        results = [e for e in events if e["type"] == "tool_result"]
        assert len(results) == 1
        assert "Nothing to change" in results[0]["result"]["error"]
        assert "name" in results[0]["result"]["error"]

        proposed = [e for e in events if e["type"] == "tool_call_proposed"]
        assert [p["action"]["id"] for p in proposed] == ["call_2"]

    def test_bulk_update_rejects_description_html(self, monkeypatch):
        """update_work_items handed description_html points at update_work_item."""
        chunks_round1 = [
            _FakeChunk(
                [
                    _FakeChoice(
                        _FakeDelta(
                            tool_calls=[
                                self._tool_call(
                                    0,
                                    "call_1",
                                    "update_work_items",
                                    {"project_id": "p", "identifiers": ["L-1"], "description_html": "<p>x</p>"},
                                )
                            ]
                        )
                    )
                ]
            ),
        ]
        chunks_round2 = [
            _FakeChunk(
                [
                    _FakeChoice(
                        _FakeDelta(
                            tool_calls=[
                                self._tool_call(
                                    0,
                                    "call_2",
                                    "update_work_item",
                                    {"project_id": "p", "identifier": "L-1", "description_html": "<p>x</p>"},
                                )
                            ]
                        )
                    )
                ]
            ),
        ]

        events = self._propose(monkeypatch, [chunks_round1, chunks_round2])

        results = [e for e in events if e["type"] == "tool_result"]
        assert len(results) == 1
        assert "call update_work_item once per item" in results[0]["result"]["error"]

        proposed = [e for e in events if e["type"] == "tool_call_proposed"]
        assert [p["action"]["id"] for p in proposed] == ["call_2"]

    def test_valid_bulk_update_is_proposed_unchanged(self, monkeypatch):
        """A bulk edit with a real field is proposed directly, with no error round."""
        chunks_round1 = [
            _FakeChunk(
                [
                    _FakeChoice(
                        _FakeDelta(
                            tool_calls=[
                                self._tool_call(
                                    0,
                                    "call_1",
                                    "update_work_items",
                                    {"project_id": "p", "identifiers": ["L-1", "L-2"], "state_id": "s-1"},
                                )
                            ]
                        )
                    )
                ]
            ),
        ]

        events = self._propose(monkeypatch, [chunks_round1])

        assert not [e for e in events if e["type"] == "tool_result"]
        proposed = [e for e in events if e["type"] == "tool_call_proposed"]
        assert len(proposed) == 1
        assert proposed[0]["action"]["tool"] == "update_work_items"
        assert "state_id" in proposed[0]["action"]["description"]
        assert "no fields" not in proposed[0]["action"]["description"]

    def test_bulk_update_needs_identifiers_or_scope(self, monkeypatch):
        chunks_round1 = [
            _FakeChunk(
                [
                    _FakeChoice(
                        _FakeDelta(
                            tool_calls=[
                                self._tool_call(
                                    0,
                                    "call_1",
                                    "update_work_items",
                                    {"project_id": "p", "priority": "high"},
                                )
                            ]
                        )
                    )
                ]
            ),
        ]
        chunks_round2 = [_FakeChunk([_FakeChoice(_FakeDelta(content="Done."))])]

        events = self._propose(monkeypatch, [chunks_round1, chunks_round2])

        results = [e for e in events if e["type"] == "tool_result"]
        assert len(results) == 1
        assert "identifiers" in results[0]["result"]["error"]
        assert "identifiers or a scope" in results[0]["result"]["error"]

    def test_problem_reports_the_right_message(self):
        """Direct unit coverage of every rule in _proposal_problem."""
        base = {"project_id": "p", "identifiers": ["L-1"]}
        assert ai_copilot._proposal_problem(_FakeUser(), "ws", "update_work_items", base) is not None
        assert (
            ai_copilot._proposal_problem(
                _FakeUser(), "ws", "update_work_items", {**base, "description_html": "<p>x</p>"}
            )
            == "update_work_items can't change names or descriptions; call update_work_item once per item."
        )
        assert (
            ai_copilot._proposal_problem(
                _FakeUser(), "ws", "update_work_items", {"project_id": "p", "priority": "high"}
            )
            == "update_work_items needs identifiers or a scope to know which work items to change."
        )
        assert ai_copilot._proposal_problem(
            _FakeUser(), "ws", "update_work_item", {"project_id": "p", "identifier": "L-1"}
        ) == (
            "Nothing to change: name at least one field to update "
            "(name, description_html, priority, state_id, assignee_ids, label_ids, start_date, "
            "target_date, parent_id, module_id, cycle_id, estimate_point)."
        )
        assert ai_copilot._proposal_problem(
            _FakeUser(), "ws", "update_module", {"project_id": "p", "module_id": "m"}
        ) is not None
        assert ai_copilot._proposal_problem(
            _FakeUser(), "ws", "update_project", {"project_id": "p"}
        ) == (
            "Nothing to change: name at least one field to update "
            "(name, identifier, description, network, timezone, estimate_id, module_view, cycle_view, "
            "issue_views_view, page_view, intake_view, is_time_tracking_enabled, default_state_id, "
            "default_assignee_id, project_lead_id, emoji, icon_prop)."
        )
        assert ai_copilot._proposal_problem(
            _FakeUser(), "ws", "move_work_items_to_project", {"project_id": "p", "target_project_id": "q"}
        ) == "Nothing to move: name the work items (identifiers) or a scope."
        # A real change passes the pre-check.
        assert ai_copilot._proposal_problem(
            _FakeUser(), "ws", "update_work_items", {**base, "priority": "high"}
        ) is None
        assert ai_copilot._proposal_problem(_FakeUser(), "ws", "update_work_item", {**base, "name": "X"}) is None
