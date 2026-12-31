# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The repeat filter never alters a normal reply, however the model streams it.

A real model streams in small pieces whose whitespace falls anywhere — a leading
space, a trailing space, one character at a time, 24-character slices. The
streamed text and the saved message must always equal exactly what the model sent.

These tests drive ``run_loop`` with a fake provider whose chunks are produced by
five different splitters, and assert the answer is byte-for-byte identical for
every split — prose, lists, tables, indented code, non-English text and double
line breaks — after a read in an earlier round.
"""

import json
import re
from types import SimpleNamespace

import pytest

from plane.utils import ai_copilot


class _ScriptedCompletions:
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
    calls = [
        SimpleNamespace(
            index=slot["index"],
            id=slot["id"],
            function=SimpleNamespace(name=slot["name"], arguments=slot["arguments"]),
        )
        for slot in tool_calls
    ]
    return SimpleNamespace(content=content, tool_calls=calls)


def _chunk(text="", tool_calls=()):
    return SimpleNamespace(choices=[SimpleNamespace(delta=_delta(text, tool_calls))])


def _call(i, name, **args):
    return {"index": i, "id": f"c{i}", "name": name, "arguments": json.dumps(args)}


def _READ(i):
    return _chunk(tool_calls=[_call(i, "get_template", template_id="t", x=i)])


# Five ways a model's answer can arrive.
def _one_chunk(text):
    return [_chunk(text)]


def _trailing_space_words(text):
    return [_chunk(p) for p in re.findall(r"\S+\s*|\s+", text)]


def _leading_space_words(text):
    return [_chunk(p) for p in re.findall(r"\s*\S+|\s+$", text)]


def _single_chars(text):
    return [_chunk(ch) for ch in text]


def _pieces_24(text):
    return [_chunk(text[i : i + 24]) for i in range(0, len(text), 24)] or [_chunk("")]


SPLITS = [
    ("one-chunk", _one_chunk),
    ("trailing-space", _trailing_space_words),
    ("leading-space", _leading_space_words),
    ("single-char", _single_chars),
    ("24-char", _pieces_24),
]

# Texts that must come through unchanged: prose, a list, a table, indented code,
# non-English text, and double line breaks.
TEXTS = {
    "prose": "The template has ten sections. It is clear and useful.",
    "list": "Steps:\n- Section one\n- Section two\n- Section three",
    "table": "| Name | State |\n| --- | --- |\n| A | Open |\n| B | Done |",
    "code": "```python\ndef f(x):\n    if x:\n        return 1\n```",
    "non-english": "Le modèle contient dix sections. Tout est clair — 日本語も。",
    "double-breaks": "First paragraph.\n\nSecond paragraph.\n\nThird paragraph.",
}


def _run(monkeypatch, rounds):
    def fake(user, slug, name, args, disabled):
        return {"text": "DATA"}

    monkeypatch.setattr(ai_copilot, "_read_result", fake)
    monkeypatch.setattr(ai_copilot, "_run_read_in_thread", fake)
    texts: list[str] = []
    events = list(
        ai_copilot.run_loop(
            _client(rounds), "m", [{"role": "user", "content": "hi"}], user=None, slug="", disabled_tools=set(),
            cap=100000,
        )
    )
    for event in events:
        if event.get("type") == "text_delta":
            texts.append(event["text"])
    return "".join(texts), events


@pytest.mark.unit
@pytest.mark.parametrize("text_name", list(TEXTS))
@pytest.mark.parametrize("split_name", [name for name, _ in SPLITS])
def test_answer_after_a_read_is_exact_for_every_split(text_name, split_name, monkeypatch):
    original = TEXTS[text_name]
    split = dict(SPLITS)[split_name]
    # Round 1: a short read. Round 2: the answer, split the chosen way.
    rounds = [[_chunk("Let me look."), _READ(0)], split(original)]
    streamed, _ = _run(monkeypatch, rounds)
    # The read narration is followed by a paragraph break, then the answer exactly.
    assert streamed.endswith("\n\n" + original)


# Repeat cases: the same answer offered in a later round must still be exact and
# shown only once, for every split.
_REPEATS = {
    "same-answer": "Nothing to create yet because the document stops early.",
    "intent-then-answer": "I'll create the template.",
}


@pytest.mark.unit
@pytest.mark.parametrize("case", list(_REPEATS))
@pytest.mark.parametrize("split_name", [name for name, _ in SPLITS])
def test_repeat_case_is_exact_and_shown_once(case, split_name, monkeypatch):
    answer = _REPEATS[case]
    split = dict(SPLITS)[split_name]
    rounds = [
        split(answer) + [_READ(0)],
        split(answer) + [_READ(1)],
        split(answer),
    ]
    streamed, _ = _run(monkeypatch, rounds)
    assert streamed.count(answer) == 1


# A closing question is not nudged (one reply), for every split.
_QUESTIONS = {
    "plain": "Would you like me to create that?",
    "markdown": "I'll create the page. **What name?**",
}


@pytest.mark.unit
@pytest.mark.parametrize("case", list(_QUESTIONS))
@pytest.mark.parametrize("split_name", [name for name, _ in SPLITS])
def test_closing_question_is_one_reply_for_every_split(case, split_name, monkeypatch):
    answer = _QUESTIONS[case]
    split = dict(SPLITS)[split_name]
    rounds = [split(answer), split(answer), split(answer)]
    streamed, _ = _run(monkeypatch, rounds)
    assert streamed.count(answer) == 1

