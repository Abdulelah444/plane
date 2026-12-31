# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Scripted turns through the copilot loop: one answer per turn, no repeats.

These drive ``run_loop`` against a fake provider whose chunks are scripted per
round (the same shape ``stream_completion`` yields), so the turn-ending rules are
pinned without a database:

- a turn that asks the user a question yields one reply, never a self-answer;
- a model that re-emits an answer it already gave is stopped, not nudged on;
- an identical read replays from the cache, with a note, and paging is never
  collapsed (page 2 is not page 1);
- text segments split by a tool call (or a round boundary) get a paragraph break.

``get_template`` is used as the read: it exercises the real ``_read_signature``
and cache path, with its run stubbed out so no database is needed.
"""

import json
from types import SimpleNamespace

import pytest

from plane.utils import ai_copilot


class _ScriptedCompletions:
    """One ``create`` call pulls the next scripted round's chunks off the list.

    Any call past the script (the turn's trailing working-note probe) gets an
    empty round, so a loop that asks for a note never indexes out of range.
    """

    def __init__(self, rounds):
        self._rounds = list(rounds)
        self.calls = 0

    def create(self, **kwargs):
        chunks = self._rounds[self.calls] if self.calls < len(self._rounds) else []
        self.calls += 1
        return iter(chunks)


def _client(rounds):
    return SimpleNamespace(chat=SimpleNamespace(completions=_ScriptedCompletions(rounds)))


def _delta(content="", tool_calls=()):
    calls = []
    for slot in tool_calls:
        calls.append(
            SimpleNamespace(
                index=slot["index"],
                id=slot["id"],
                function=SimpleNamespace(name=slot["name"], arguments=slot["arguments"]),
            )
        )
    return SimpleNamespace(content=content, tool_calls=calls)


def _chunk(text="", tool_calls=()):
    return SimpleNamespace(choices=[SimpleNamespace(delta=_delta(text, tool_calls))])


def _run_turn(rounds, monkeypatch, read_payload=None, read_cache=None):
    """Run ``run_loop`` over ``rounds``, with reads stubbed to ``read_payload``.

    Returns the streamed ``text_delta`` texts, the ``tool_result`` events, and
    how many times ``_read_result`` actually ran (the cache should skip the
    second identical call). ``read_cache`` seeds the conversation-level cache.
    """
    calls = {"reads": 0}

    def fake_read(user, slug, name, args, disabled_tools):
        calls["reads"] += 1
        return read_payload if read_payload is not None else {"name": name}

    def fake_read_thread(user, slug, name, args, disabled_tools):
        return fake_read(user, slug, name, args, disabled_tools)

    monkeypatch.setattr(ai_copilot, "_read_result", fake_read)
    monkeypatch.setattr(ai_copilot, "_run_read_in_thread", fake_read_thread)

    texts: list[str] = []
    results: list[dict] = []
    events = list(
        ai_copilot.run_loop(
            _client(rounds),
            "stub-model",
            [{"role": "user", "content": "hi"}],
            user=None,
            slug="",
            disabled_tools=set(),
            cap=10000,
            read_cache=read_cache,
        )
    )
    for event in events:
        if event.get("type") == "text_delta":
            texts.append(event["text"])
        elif event.get("type") == "tool_result":
            results.append(event)
    return texts, results, calls["reads"], events


def _get_template_call(index, template_id="tpl-1", **extra):
    args = {"template_id": template_id, **extra}
    return {"index": index, "id": f"call_{index}", "name": "get_template", "arguments": json.dumps(args)}


@pytest.mark.unit
class TestOneAnswerPerTurn:
    def test_a_question_produces_one_reply_with_no_repeated_sentence(self, monkeypatch):
        # Round 1: the model asks the user a question and calls no tool. The turn
        # must end there — no nudge, no second, re-worded copy of the answer.
        rounds = [
            [_chunk("Would you like "), _chunk("me to create that?")],
            [_chunk("Here is the answer again.")],  # must never be reached
        ]
        texts, _, _, _ = _run_turn(rounds, monkeypatch)
        assert "".join(texts).strip() == "Would you like me to create that?"
        assert "Would you like me to create that?" in "".join(texts)

    def test_an_intent_with_no_tool_call_does_continue(self, monkeypatch):
        # A bare "I'll create…" with no tool call is a promise, not an end: the
        # loop continues so the announced action happens next round.
        rounds = [
            [_chunk("I'll create the template.")],
            [_chunk("Done: the template is created.")],
        ]
        texts, _, _, _ = _run_turn(rounds, monkeypatch)
        assert "I'll create the template." in "".join(texts)
        assert "Done: the template is created." in "".join(texts)

    def test_a_repeated_reply_is_stopped_and_not_shown_again(self, monkeypatch):
        # Round 1 announces an intent, so the loop continues; round 2 re-emits
        # the same sentence, which is a repeat: the turn stops and the duplicate
        # never reaches the reply.
        rounds = [
            [_chunk("I'll create the template.")],
            [_chunk("I'll create the template.")],
            [_chunk("I'll create the template.")],  # must never be reached
        ]
        texts, _, _, _ = _run_turn(rounds, monkeypatch)
        joined = "".join(texts)
        assert joined.count("I'll create the template.") == 1
        assert "stop to avoid repeating" in joined

    def test_text_segments_around_a_tool_call_are_separated_by_a_break(self, monkeypatch):
        # The model writes "…via a create_template call", then (after the call)
        # "Nothing to create yet." The two runs must not join as one word.
        rounds = [
            [
                _chunk("Done via the create_template call."),
                _chunk(tool_calls=[_get_template_call(0)]),
                _chunk("Nothing to create yet."),
            ],
            [_chunk("All good.")],
        ]
        texts, _, _, _ = _run_turn(rounds, monkeypatch, read_payload={"sections": ["A"]})
        joined = "".join(texts)
        assert "call.\n\nNothing to create yet." in joined
        assert "call.Nothing" not in joined

    def test_text_across_rounds_is_separated_by_a_break(self, monkeypatch):
        # Round 1 announces (no tool call), round 2 answers; the two are separate
        # segments and must not run together.
        rounds = [
            [_chunk("I'll create the template via the create_template call.")],
            [_chunk("Nothing to create yet.")],
        ]
        texts, _, _, _ = _run_turn(rounds, monkeypatch)
        joined = "".join(texts)
        assert "call.\n\nNothing to create yet." in joined
        assert "call.Nothing" not in joined


@pytest.mark.unit
class TestReadCache:
    def test_the_second_identical_get_template_is_served_from_cache(self, monkeypatch):
        # One round calls get_template twice with the same arguments; the second
        # is replayed from the cache (no second read), marked with a note.
        rounds = [
            [
                _chunk(),
                _chunk(tool_calls=[_get_template_call(0), _get_template_call(1)]),
            ],
            [_chunk("Done.")],
        ]
        texts, results, reads, _ = _run_turn(rounds, monkeypatch, read_payload={"sections": ["A"]})
        assert reads == 1
        get_results = [r for r in results if r["tool"] == "get_template"]
        assert len(get_results) == 2
        assert "cached" not in get_results[0]["result"]
        assert get_results[1]["result"].get("cached") is True
        assert "Done" in "".join(texts)

    def test_paging_is_not_collapsed_by_the_cache(self, monkeypatch):
        # A 3-page document read across three rounds runs three reads; the
        # cursor differs, so each page reaches the model.
        rounds = [
            [_chunk(tool_calls=[_get_template_call(0)])],
            [_chunk(tool_calls=[_get_template_call(0, cursor="p2")])],
            [_chunk(tool_calls=[_get_template_call(0, cursor="p3")])],
            [_chunk("Done.")],
        ]
        _, _, reads, _ = _run_turn(rounds, monkeypatch, read_payload={"sections": ["A"]})
        assert reads == 3

    def test_a_seeded_cache_replays_across_turns(self, monkeypatch):
        # A read already answered in an earlier turn (seeded cache) is not re-run.
        read_cache = {("get_template", (("template_id", "tpl-1"),)): {"sections": ["A"]}}
        rounds = [[_chunk(tool_calls=[_get_template_call(0)])], [_chunk("Done.")]]
        _, results, reads, _ = _run_turn(rounds, monkeypatch, read_payload={"sections": ["A"]}, read_cache=read_cache)
        assert reads == 0
        assert results[0]["result"].get("cached") is True


@pytest.mark.unit
class TestAnnounceDetection:
    def test_intent_survives_a_preamble_and_a_past_tense(self):
        assert ai_copilot._announces_action("There are 3 open items. I'll create the summary now.")
        assert ai_copilot._announces_action("The project was created last week. Let me update the module.")
        assert ai_copilot._announces_action("I'll create the page. Here is what it will contain: A, B.")

    def test_a_closing_question_or_conclusion_stops(self):
        assert not ai_copilot._announces_action("I'll create it once you confirm. Which name do you want")
        assert not ai_copilot._announces_action("I'm going to create the template. Nothing to create yet.")
