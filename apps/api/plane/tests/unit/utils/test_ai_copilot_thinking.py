# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The copilot's live thinking: where it comes from, and that it never leaks.

Three sources, each driven through ``propose_turn`` with a stub provider:

- ``native``: the provider streams ``reasoning_content`` next to the answer.
- ``inline``: the model writes ``<thinking>…</thinking>`` inside its text.
- ``fallback``: neither, so the model is asked for a plain-words note.

Plus the awkward case the UI must survive: a provider that sends the whole
answer in a single chunk, and inline tags split across chunks at every boundary.
The answer must never contain a thinking tag, in any of them.
"""

import json

import pytest

from plane.utils import ai_copilot
from plane.utils.copilot_thinking import (
    INLINE_THINKING_INSTRUCTION,
    SOURCE_FALLBACK,
    SOURCE_INLINE,
    SOURCE_NATIVE,
    InlineThinkingParser,
    native_reasoning,
    resolve_source,
    strip_inline_thinking,
)


class _Delta:
    def __init__(self, content=None, tool_calls=None, reasoning=None):
        self.content = content
        self.tool_calls = tool_calls
        # ``reasoning_content`` is the field DeepSeek/vLLM use; a bare
        # ``reasoning`` is OpenRouter's. One attribute carries whichever the
        # test named, and the others stay absent (getattr returns None).
        if reasoning is not None:
            self.reasoning_content = reasoning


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


class _Completions:
    """Answers each model call from a queue of chunk lists.

    ``reasoning_source`` on the provider under test steers which field the stub
    fills, so one helper drives all three sources.
    """

    def __init__(self, rounds):
        self._rounds = list(rounds)
        self.sent = []

    def create(self, **kwargs):
        self.sent.append(kwargs)
        return _Stream(self._rounds.pop(0) if self._rounds else [])


class _Client:
    def __init__(self, rounds):
        self.chat = type("Chat", (), {"completions": _Completions(rounds)})()


class _User:
    is_authenticated = True


def _provider(reasoning_source=""):
    return type(
        "P",
        (),
        {
            "api_key": "k",
            "base_url": "https://x/v1",
            "model": "stub-model",
            "label": "stub",
            "source": "user",
            "reasoning_source": reasoning_source,
        },
    )()


def _run(monkeypatch, rounds):
    client = _Client(rounds)
    monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: client)
    events = list(ai_copilot.propose_turn(_provider(), _User(), "ws", [{"role": "user", "content": "hi"}]))
    return client, events


def _types(events):
    return [event["type"] for event in events]


def _text(events, kind="text_delta"):
    return "".join(event.get("text") or "" for event in events if event["type"] == kind)


@pytest.mark.unit
class TestNativeReasoning:
    def test_reasoning_content_streams_as_reasoning_delta_and_never_in_the_answer(self, monkeypatch):
        rounds = [
            [
                _Chunk([_Choice(_Delta(reasoning="The user said hi; "))]),
                _Chunk([_Choice(_Delta(reasoning="answer plainly."))]),
                _Chunk([_Choice(_Delta(content="Hello! How can I help?"))]),
            ]
        ]
        _, events = _run(monkeypatch, rounds)

        assert _text(events, "reasoning_delta") == "The user said hi; answer plainly."
        assert _text(events) == "Hello! How can I help?"
        # The reasoning is streamed before the answer starts.
        assert _types(events).index("reasoning_delta") < _types(events).index("text_delta")

    def test_every_known_field_name_is_read(self):
        for field in ("reasoning_content", "reasoning", "thinking", "reasoning_text"):
            delta = type("D", (), {field: "why"})()
            assert native_reasoning(delta) == "why", field
        # A non-string value (a structured block, None) is ignored, not shown.
        assert native_reasoning(type("D", (), {"reasoning_content": None})()) == ""

    def test_done_carries_no_working_notes_on_the_native_path(self, monkeypatch):
        rounds = [[_Chunk([_Choice(_Delta(reasoning="why"))]), _Chunk([_Choice(_Delta(content="ok"))])]]
        _, events = _run(monkeypatch, rounds)
        assert events[-1]["type"] == "done"
        assert events[-1]["thinking"] == []


@pytest.mark.unit
class TestInlineThinking:
    def test_tags_are_split_off_and_never_shown(self, monkeypatch):
        rounds = [
            [
                _Chunk([_Choice(_Delta(content="Let me think. <think"))]),
                _Chunk([_Choice(_Delta(content="ing>Two items and one link.</thinking>Here: A then B."))]),
            ]
        ]
        _, events = _run(monkeypatch, rounds)

        assert _text(events) == "Let me think. Here: A then B."
        assert _text(events, "reasoning_delta") == "Two items and one link."
        assert "<think" not in _text(events) and "thinking>" not in _text(events)

    @pytest.mark.parametrize("size", [1, 2, 3, 5, 8])
    def test_tags_split_at_every_boundary(self, size):
        text = "a<thinking>why b</thinking>c<thought>and d</thought>e"
        parser = InlineThinkingParser()
        answer = thinking = ""
        for start in range(0, len(text), size):
            a, t = parser.feed(text[start : start + size])
            answer += a
            thinking += t
        a, t = parser.flush()
        assert (answer + a, thinking + t) == ("ace", "why band d")

    def test_stray_angle_brackets_are_left_alone(self):
        assert strip_inline_thinking("if x < y and z > w") == ("if x < y and z > w", "")

    def test_a_half_written_tag_at_the_end_is_released_as_text(self):
        parser = InlineThinkingParser()
        answer, _ = parser.feed("done, see <thin")
        tail, _ = parser.flush()
        assert (answer + tail) == "done, see <thin"


@pytest.mark.unit
class TestFallbackNote:
    def test_neither_source_asks_for_one_note_in_the_models_own_words(self, monkeypatch):
        # Round 1: a plain answer with no reasoning and no tags. The loop then
        # asks for a working note; the stub's second call answers with one.
        rounds = [
            [_Chunk([_Choice(_Delta(content="Here is the answer."))])],
            [_Chunk([_Choice(_Delta(content="They asked for a greeting."))])],
        ]
        client, events = _run(monkeypatch, rounds)

        assert _types(events).count("reasoning_delta") == 1
        assert "They asked for a greeting." in _text(events, "reasoning_delta")
        # The answer is untouched by the note, and the note is on the done event
        # so a reload can show it again.
        assert _text(events) == "Here is the answer."
        assert events[-1]["thinking"] == ["They asked for a greeting."]

    def test_the_note_call_keeps_the_note_out_of_the_conversation(self, monkeypatch):
        rounds = [
            [_Chunk([_Choice(_Delta(content="Answer."))])],
            [_Chunk([_Choice(_Delta(content="A note."))])],
        ]
        client, _ = _run(monkeypatch, rounds)
        # Two model calls: the answer, then the note. The note request is a copy
        # of the conversation plus one instruction, so its own answer is never
        # appended — a later round cannot see it.
        assert len(client.chat.completions.sent) == 2
        note_request = client.chat.completions.sent[1]["messages"]
        assert note_request[-1]["role"] == "user"
        assert "working note" in note_request[-1]["content"]

    def test_a_pinned_fallback_source_is_honoured(self, monkeypatch):
        rounds = [
            [_Chunk([_Choice(_Delta(content="Answer."))])],
            [_Chunk([_Choice(_Delta(content="A pinned note."))])],
        ]
        client = _Client(rounds)
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: client)
        events = list(
            ai_copilot.propose_turn(_provider(SOURCE_FALLBACK), _User(), "ws", [{"role": "user", "content": "hi"}])
        )
        assert "A pinned note." in _text(events, "reasoning_delta")

    def test_a_failed_note_loses_the_note_not_the_turn(self, monkeypatch):
        rounds = [[_Chunk([_Choice(_Delta(content="Answer."))])]]

        class _Boom(_Completions):
            def create(self, **kwargs):
                if len(self.sent) == 0:
                    return super().create(**kwargs)
                raise RuntimeError("provider down")

        client = _Client(rounds)
        client.chat.completions.__class__ = _Boom
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: client)
        events = list(ai_copilot.propose_turn(_provider(), _User(), "ws", [{"role": "user", "content": "hi"}]))
        assert events[-1]["type"] == "done"
        assert _text(events) == "Answer."


@pytest.mark.unit
class TestSingleChunk:
    def test_everything_in_one_chunk_still_routes_thinking_and_answer(self, monkeypatch):
        """A provider that sends the whole reply at once must not leak tags."""
        rounds = [[_Chunk([_Choice(_Delta(content="<thinking>first, read them</thinking>All four are linked."))])]]
        _, events = _run(monkeypatch, rounds)
        assert _text(events) == "All four are linked."
        assert _text(events, "reasoning_delta") == "first, read them"

    def test_native_reasoning_and_answer_in_one_chunk(self, monkeypatch):
        rounds = [[_Chunk([_Choice(_Delta(content="Both.", reasoning="Considered."))])]]
        _, events = _run(monkeypatch, rounds)
        assert _text(events, "reasoning_delta") == "Considered."
        assert _text(events) == "Both."


@pytest.mark.unit
class TestSourceResolution:
    def test_override_is_read_defensively(self):
        assert resolve_source("") == "auto"
        assert resolve_source("  NATIVE ") == SOURCE_NATIVE
        assert resolve_source("inline") == SOURCE_INLINE
        assert resolve_source("nonsense") == "auto"


@pytest.mark.unit
class TestWireShape:
    def test_reasoning_events_carry_only_type_and_text(self, monkeypatch):
        rounds = [[_Chunk([_Choice(_Delta(content="<thought>x</thought>y"))])]]
        _, events = _run(monkeypatch, rounds)
        reasoning = [e for e in events if e["type"] == "reasoning_delta"]
        assert reasoning and all(set(e) == {"type", "text"} for e in reasoning)
        # Existing events keep their shape; done gains ``thinking``, the turn's
        # own ``trace_id``, and the model/provider it ran on.
        assert set(events[-1]) == {"type", "proposed", "usage", "thinking", "trace_id", "model", "provider_id"}
        assert json.dumps(events, default=str)  # serialisable for the Redis stream


class _Scripted(_Completions):
    """Answers each model call from a function of the request.

    The inline mode asks for thinking up front, so a stub has to answer *as*
    the model would: write tags when told to, plain text when it ignores them.
    """

    def __init__(self, answer):
        super().__init__([])
        self._answer = answer

    def create(self, **kwargs):
        self.sent.append(kwargs)
        return _Stream(self._answer(kwargs))


def _asked_inline(request) -> bool:
    """Whether the request's trailing message carries the inline instruction."""
    return INLINE_THINKING_INSTRUCTION in (request["messages"][-1].get("content") or "")


def _run_scripted(monkeypatch, answer, reasoning_source=""):
    client = _Client([])
    client.chat.completions = _Scripted(answer)
    monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: client)
    events = list(
        ai_copilot.propose_turn(_provider(reasoning_source), _User(), "ws", [{"role": "user", "content": "hi"}])
    )
    return client, events


def _obeys(request):
    """A model that writes <thinking>, streamed in six-character pieces."""
    if not _asked_inline(request):
        return [_Chunk([_Choice(_Delta(content="Plain, no working."))])]
    text = "<thinking>The user wants a greeting; answer plainly.</thinking>Hello!"
    return [_Chunk([_Choice(_Delta(content=text[i : i + 6]))]) for i in range(0, len(text), 6)]


def _ignores(request):
    """A model that writes no tags and nothing on a reasoning channel."""
    return [_Chunk([_Choice(_Delta(content="Here you go."))])]


def _native(request):
    return [
        _Chunk([_Choice(_Delta(reasoning="Considered the greeting."))]),
        _Chunk([_Choice(_Delta(content="Hi!"))]),
    ]


@pytest.mark.unit
class TestInlineInstruction:
    def test_auto_without_native_asks_for_thinking_tags(self, monkeypatch):
        client, events = _run_scripted(monkeypatch, _obeys)

        assert _asked_inline(client.chat.completions.sent[0])
        # The thought streams as its own block; the tags never reach the answer.
        assert _text(events, "reasoning_delta") == "The user wants a greeting; answer plainly."
        assert _text(events) == "Hello!"
        assert "<thinking>" not in _text(events) and "</thinking>" not in _text(events)

    def test_a_pinned_inline_source_asks_too(self, monkeypatch):
        client, _ = _run_scripted(monkeypatch, _obeys, reasoning_source=SOURCE_INLINE)
        assert _asked_inline(client.chat.completions.sent[0])

    @pytest.mark.parametrize("size", [1, 2, 3, 4, 7, 12])
    def test_tags_split_at_every_chunk_size_never_reach_the_answer(self, monkeypatch, size):
        text = "<thinking>plan, then do it</thinking>Done in two steps."

        def answer(request):
            return [_Chunk([_Choice(_Delta(content=text[i : i + size]))]) for i in range(0, len(text), size)]

        _, events = _run_scripted(monkeypatch, answer)
        assert _text(events) == "Done in two steps."
        assert _text(events, "reasoning_delta") == "plan, then do it"
        assert "<" not in _text(events) and ">" not in _text(events)

    def test_a_native_reasoning_model_gets_no_note(self, monkeypatch):
        # An ``auto`` provider cannot be known native until it streams, so the
        # instruction rides along; what matters is that the native reasoning is
        # shown as-is and no note is ever asked on top of it.
        client, events = _run_scripted(monkeypatch, _native)
        assert len(client.chat.completions.sent) == 1
        assert _text(events, "reasoning_delta") == "Considered the greeting."
        assert _text(events) == "Hi!"
        assert events[-1]["thinking"] == []

    def test_a_pinned_native_source_is_not_asked(self, monkeypatch):
        client, _ = _run_scripted(monkeypatch, _native, reasoning_source=SOURCE_NATIVE)
        assert not _asked_inline(client.chat.completions.sent[0])

    def test_a_model_that_ignores_the_instruction_still_gets_the_note(self, monkeypatch):
        def answer(request):
            if "working note" in (request["messages"][-1].get("content") or ""):
                return [_Chunk([_Choice(_Delta(content="They said hi; reply briefly."))])]
            return _ignores(request)

        client, events = _run_scripted(monkeypatch, answer)
        # Asked for tags, then asked once for a note as the last resort.
        assert _asked_inline(client.chat.completions.sent[0])
        assert "working note" in client.chat.completions.sent[-1]["messages"][-1]["content"]
        assert _text(events) == "Here you go."
        assert "They said hi; reply briefly." in _text(events, "reasoning_delta")
        assert events[-1]["thinking"] == ["They said hi; reply briefly."]

    def test_a_model_that_obeys_gets_no_note(self, monkeypatch):
        client, events = _run_scripted(monkeypatch, _obeys)
        assert len(client.chat.completions.sent) == 1
        assert events[-1]["thinking"] == []

    def test_a_quiet_tool_round_does_not_get_a_note_before_the_next_round(self, monkeypatch):
        # Round 1 calls a read and writes no thinking. In this mode the note is
        # the turn's last resort, asked once when the turn ends — never a model
        # call of its own before the next round, which would eat a scripted round.
        def answer(request):
            if len(request["messages"]) <= 2:
                return [_Chunk([_Choice(_Delta(tool_calls=[_ToolCall(0, "c1", "describe", {"entity": "project"})]))])]
            return [_Chunk([_Choice(_Delta(content="<thinking>Looked it up.</thinking>Done."))])]

        client, events = _run_scripted(monkeypatch, answer)
        assert len(client.chat.completions.sent) == 2
        assert _text(events) == "Done."
        assert _text(events, "reasoning_delta") == "Looked it up."


@pytest.mark.unit
class TestInlineInstructionScope:
    def test_the_turn_replies_do_not_carry_the_instruction(self, monkeypatch):
        # Round 1 writes tags and calls a read, so a second round asks again.
        # Each request's own conversation (system prompt aside) must not repeat
        # the instruction: it belongs to the trailing message of that request.
        def answer(request):
            if len(request["messages"]) <= 2:
                return [
                    _Chunk([_Choice(_Delta(content="<thinking>One lookup first.</thinking>"))]),
                    _Chunk([_Choice(_Delta(tool_calls=[_ToolCall(0, "c1", "describe", {"entity": "project"})]))]),
                ]
            return [_Chunk([_Choice(_Delta(content="<thinking>Now I know.</thinking>Done."))])]

        client, events = _run_scripted(monkeypatch, answer)
        assert len(client.chat.completions.sent) == 2
        for request in client.chat.completions.sent:
            originals = request["messages"][:-1]
            assert all("Begin every reply" not in str(m.get("content") or "") for m in originals)
        assert _text(events) == "Done."
        assert _text(events, "reasoning_delta") == "One lookup first.Now I know."


class _Function:
    def __init__(self, name, arguments):
        self.name = name
        self.arguments = arguments


class _ToolCall:
    def __init__(self, index, id, name, arguments):
        self.index = index
        self.id = id
        self.function = _Function(name, json.dumps(arguments))
