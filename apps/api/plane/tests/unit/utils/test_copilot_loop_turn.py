# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Scripted turns through the copilot loop: one answer per turn, no repeats.

These drive ``run_loop`` against a fake provider whose chunks are scripted per
round (the same shape ``stream_completion`` yields), so the turn-ending rules are
pinned without a database:

- a turn that asks the user a question yields one reply, never a self-answer;
- a model that re-emits, in a later round, a passage it already wrote is stopped
  (and a reply that merely repeats a line inside itself is left alone);
- an identical read replays from the cache, with a note, and paging is never
  collapsed (page 2 is not page 1);
- text segments split by a tool call (or a round boundary) get a paragraph break.

``get_template`` is used as the read: it exercises the real ``_read_signature``
and cache path, with its run stubbed out so no database is needed.
"""

import json
import re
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


def _run_turn(rounds, monkeypatch, read_payload=None):
    """Run ``run_loop`` over ``rounds``, with reads stubbed to ``read_payload``."""
    calls = {"reads": 0}

    def fake_read(user, slug, name, args, disabled_tools):
        calls["reads"] += 1
        return read_payload if read_payload is not None else {"name": name}

    monkeypatch.setattr(ai_copilot, "_read_result", fake_read)
    monkeypatch.setattr(ai_copilot, "_run_read_in_thread", fake_read)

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
            cap=100000,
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


def _word_by_word(text):
    """Split ``text`` into per-word chunks, the way a real provider streams."""
    return [_chunk(p) for p in re.findall(r"\S+\s*|\s+", text)]


@pytest.mark.unit
class TestOneAnswerPerTurn:
    def test_a_question_produces_one_reply_with_no_repeated_sentence(self, monkeypatch):
        rounds = [
            [_chunk("Would you like "), _chunk("me to create that?")],
            [_chunk("Here is the answer again.")],  # must never be reached
        ]
        texts, _, _, _ = _run_turn(rounds, monkeypatch)
        assert "".join(texts).strip() == "Would you like me to create that?"
        assert "Here is the answer again." not in "".join(texts)

    def test_an_intent_with_no_tool_call_does_continue(self, monkeypatch):
        rounds = [
            [_chunk("I'll create the template.")],
            [_chunk("Done: the template is created.")],
        ]
        texts, _, _, _ = _run_turn(rounds, monkeypatch)
        assert "I'll create the template." in "".join(texts)
        assert "Done: the template is created." in "".join(texts)

    def test_a_repeated_round_is_stopped(self, monkeypatch):
        # Round 1 announces an intent (continues); round 2 re-emits the same
        # sentence, which is a repeat across rounds, so the turn stops and round 3
        # never runs. Live streaming already showed round 1 and round 2.
        rounds = [
            [_chunk("I'll create the template.")],
            [_chunk("I'll create the template.")],
            [_chunk("A third time.")],  # must never be reached
        ]
        texts, _, _, _ = _run_turn(rounds, monkeypatch)
        joined = "".join(texts)
        assert "A third time." not in joined
        assert "stop to avoid repeating" in joined

    def test_a_repeated_passage_streamed_word_by_word_is_stopped(self, monkeypatch):
        # The same answer in three rounds, wrapped in tool calls, each streamed
        # verbatim word by word: the turn must stop, and never show a third copy.
        answer = "Nothing to create yet because the document stops early."
        rounds = [
            _word_by_word(answer) + [_chunk(tool_calls=[_get_template_call(0)])],
            _word_by_word(answer) + [_chunk(tool_calls=[_get_template_call(0, x=1)])],
            _word_by_word(answer),
        ]
        texts, _, _, _ = _run_turn(rounds, monkeypatch)
        joined = "".join(texts)
        assert joined.count("Nothing to create yet because the document stops early") == 2

    def test_two_tables_in_one_reply_are_shown_whole_and_once(self, monkeypatch):
        # A repeated table header and separator inside ONE reply is normal: nothing
        # is dropped and the reply is printed exactly once.
        reply = (
            "Here are the modules.\n\n"
            "| Name | State |\n| --- | --- |\n| A | Open |\n\n"
            "Here are the cycles.\n\n"
            "| Name | State |\n| --- | --- |\n| B | Done |\n\n"
            "Ask me for more."
        )
        rounds = [[_chunk(reply)]]
        texts, _, _, _ = _run_turn(rounds, monkeypatch)
        joined = "".join(texts)
        assert joined.count("Here are the modules.") == 1
        assert joined.count("| Name | State |") == 2
        assert joined.count("| A | Open |") == 1
        assert joined.count("| B | Done |") == 1

    def test_a_list_with_a_repeated_line_is_shown_whole_and_once(self, monkeypatch):
        reply = (
            "Item one:\n- Assigned to: Sara\n- Due: Friday\n\n"
            "Item two:\n- Assigned to: Sara\n- Due: Monday\n"
        )
        rounds = [[_chunk(reply)]]
        texts, _, _, _ = _run_turn(rounds, monkeypatch)
        joined = "".join(texts)
        assert joined.count("- Assigned to: Sara") == 2
        assert joined.count("Item one:") == 1

    def test_text_segments_around_a_tool_call_are_separated_by_a_break(self, monkeypatch):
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
        rounds = [
            [_chunk(tool_calls=[_get_template_call(0)])],
            [_chunk(tool_calls=[_get_template_call(0, cursor="p2")])],
            [_chunk(tool_calls=[_get_template_call(0, cursor="p3")])],
            [_chunk("Done.")],
        ]
        _, _, reads, _ = _run_turn(rounds, monkeypatch, read_payload={"sections": ["A"]})
        assert reads == 3


@pytest.mark.unit
class TestAnnounceDetection:
    def test_intent_survives_a_preamble_and_a_past_tense(self):
        assert ai_copilot._announces_action("There are 3 open items. I'll create the summary now.")
        assert ai_copilot._announces_action("The project was created last week. Let me update the module.")
        assert ai_copilot._announces_action("I'll create the page. Here is what it will contain: A, B.")

    def test_a_closing_question_or_conclusion_stops(self):
        assert not ai_copilot._announces_action("I'll create it once you confirm. Which name do you want")
        assert not ai_copilot._announces_action("I'm going to create the template. Nothing to create yet.")
