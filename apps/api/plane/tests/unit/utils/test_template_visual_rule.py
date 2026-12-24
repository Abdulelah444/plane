# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""A visual section either works or says plainly why it cannot (template fill 5/9).

One rule decides whether a visual block is offered to the model, and the schema,
the example, the validation and the renderer all read it. A bare ``html`` block
on a section whose author wrote instructions for it is meant — the author wrote
"Visual document" and added the block, so it is offered with the section's own
prompt as its instruction. A block that is turned off (``enabled: false`` with
nothing on the block, or no instructions anywhere) is never sent, never required
and never drawn; when it is a section's only block the section says so in words
without a model call.
"""

import json

import pytest

from plane.utils import template_generation as tg
from plane.utils.template_blocks import (
    is_visual_off,
    render_blocks,
    validate_blocks,
    visual_offer,
)


def _messages(monkeypatch, answers, section):
    """The messages the model was sent for one section, and the section's outcome."""
    sent = []

    def create(*_args, messages=None, **_kwargs):
        sent.append(messages)
        content = answers.pop(0) if len(answers) > 1 else answers[0]
        message = type("M", (), {"content": content})()
        choice = type("C", (), {"message": message, "finish_reason": "stop"})()
        return type("R", (), {"choices": [choice]})()

    client = type("Client", (), {"chat": type("Chat", (), {"completions": type("C", (), {"create": create})()})()})()
    monkeypatch.setattr(tg, "_client", lambda provider: client)
    outcome = tg.generate_section(PROVIDER, section, "source", None)
    return sent, outcome


PROVIDER = type("P", (), {"model": "stub", "api_key": "k", "base_url": "http://localhost:9/v1"})()


def _recording_client(calls: list):
    """A stub model that records each call and answers with prose."""

    def create(*_args, **_kwargs):
        calls.append(_args)
        message = type("M", (), {"content": json.dumps({"0": {"paragraphs": ["ok"]}})})()
        choice = type("C", (), {"message": message, "finish_reason": "stop"})()
        return type("R", (), {"choices": [choice]})()

    return type("Client", (), {"chat": type("Chat", (), {"completions": type("C", (), {"create": create})()})()})()


DOCUMENT = "<!doctype html><html><body><p>one</p></body></html>"

TABLE = {"type": "table", "columns": [{"key": "what", "label": "What"}]}


def _table_answer(what: str) -> dict:
    return {"rows": [{"what": what}]}


@pytest.mark.unit
class TestOneRule:
    """``visual_offer`` and ``is_visual_off`` are the only place the rule lives."""

    def test_a_bare_html_block_on_an_instructed_section_is_offered(self):
        section = {"prompt": "Visual document", "blocks": [{"type": "html"}]}
        assert visual_offer(section["blocks"][0], section) == {
            "offered": True,
            "reason": "",
            "instruction": "Visual document",
        }

    def test_an_explicitly_disabled_block_with_nothing_on_it_stays_off(self):
        section = {"prompt": "Visual document", "blocks": [{"type": "html", "enabled": False}]}
        assert visual_offer(section["blocks"][0], section)["offered"] is False
        assert is_visual_off(section["blocks"][0], section) is True

    def test_a_disabled_block_that_names_its_kind_is_still_meant(self):
        section = {"prompt": "p", "blocks": [{"type": "html", "enabled": False, "kind": "mermaid"}]}
        assert visual_offer(section["blocks"][0], section)["offered"] is True

    def test_a_disabled_block_with_its_own_prompt_is_still_meant(self):
        section = {"prompt": "p", "blocks": [{"type": "html", "enabled": False, "prompt": "A chart"}]}
        assert visual_offer(section["blocks"][0], section)["offered"] is True

    def test_no_instructions_anywhere_keeps_a_bare_block_off(self):
        section = {"prompt": "  ", "blocks": [{"type": "html"}]}
        offer = visual_offer(section["blocks"][0], section)
        assert offer["offered"] is False
        assert offer["reason"]

    def test_an_enabled_block_is_offered_even_with_no_instructions(self):
        section = {"blocks": [{"type": "html", "enabled": True}]}
        assert visual_offer(section["blocks"][0], section)["offered"] is True

    def test_a_section_allow_html_flag_offers_it(self):
        section = {"allow_html": True, "blocks": [{"type": "html"}]}
        assert visual_offer(section["blocks"][0], section)["offered"] is True

    def test_mermaid_and_chart_blocks_follow_their_section(self):
        section = {"prompt": "The flow", "blocks": [{"type": "mermaid"}, {"type": "chart"}]}
        for block in section["blocks"]:
            assert visual_offer(block, section)["offered"] is True

    def test_a_bare_mermaid_block_with_no_instructions_anywhere_is_off(self):
        section = {"prompt": "  ", "blocks": [{"type": "mermaid"}]}
        assert visual_offer(section["blocks"][0], section)["offered"] is False

    def test_a_bare_block_takes_the_section_instruction(self):
        section = {"prompt": "The signup flow", "blocks": [{"type": "html", "prompt": "its own words"}]}
        offer = visual_offer(section["blocks"][0], section)
        # The block's own prompt wins; the section's is the fallback.
        assert offer["instruction"] == "its own words"


@pytest.mark.unit
class TestTheSchemaTheExampleAndTheValidatorAgree:
    def test_a_bare_html_block_is_sent_with_the_section_instructions(self, monkeypatch):
        section = {"heading": "Visual", "prompt": "Visual document", "blocks": [{"type": "html"}]}
        sent, outcome = _messages(monkeypatch, [json.dumps({"0": {"html": DOCUMENT}})], section)

        schema = json.loads(tg._schema_for_model(section))
        assert [block["index"] for block in schema] == ["0"]
        assert schema[0]["prompt"] == "Visual document"
        assert '"html"' in sent[0][0]["content"]
        assert outcome["status"] == "done", outcome
        # And it is drawn, as a real block.
        html = render_blocks(section["blocks"], outcome["data"])
        assert 'data-block-kind="htmlBlock"' in html

    def test_the_example_answers_the_bare_block(self):
        section = {"prompt": "Visual document", "blocks": [{"type": "html"}]}
        assert list(tg.example_answers(section)) == ["0"]

    def test_a_turned_off_block_is_not_required(self):
        section = {"prompt": "Visual document", "blocks": [{"type": "html", "enabled": False}]}
        # The model wrote nothing for it; that is not an error.
        assert validate_blocks(section["blocks"], {}, section) == []
        assert render_blocks(section["blocks"], {}, section=section) == ""

    def test_a_mixed_section_keeps_its_positions_and_draws_both_tables(self):
        section = {
            "heading": "Mixed",
            "prompt": "Rows",
            "blocks": [
                dict(TABLE),
                {"type": "html", "enabled": False},
                {"type": "table", "columns": [{"key": "what", "label": "What"}]},
            ],
        }
        offered = tg._offered_blocks(section)
        assert [block["index"] for block in offered] == ["0", "2"]
        assert list(tg.example_answers(section)) == ["0", "2"]

        data = {"0": _table_answer("first"), "2": _table_answer("second")}
        assert validate_blocks(section["blocks"], data, section) == []
        html = render_blocks(section["blocks"], data, section=section)
        assert html.count("<table>") == 2
        assert "first" in html and "second" in html
        # The turned-off block draws nothing at all.
        assert "data-block" not in html

    def test_both_tables_are_sent_with_their_own_positions(self, monkeypatch):
        section = {
            "heading": "Mixed",
            "prompt": "Rows",
            "blocks": [dict(TABLE), {"type": "html", "enabled": False}, dict(TABLE)],
        }
        answer = json.dumps({"0": _table_answer("first"), "2": _table_answer("second")})
        sent, outcome = _messages(monkeypatch, [answer], section)
        system = sent[0][0]["content"]
        assert '"index": "0"' in system and '"index": "2"' in system
        assert '"index": "1"' not in system
        assert outcome["status"] == "done", outcome


@pytest.mark.unit
class TestASectionWhoseOnlyBlockIsOff:
    def test_no_model_call_and_a_clear_reason(self, monkeypatch):
        calls = []
        monkeypatch.setattr(tg, "_client", lambda provider: _recording_client(calls))

        class _Section:
            key = "visual"
            heading = "Visual document"
            placeholder = ""
            prompt = ""
            blocks = [{"type": "html"}]
            source = "generated"
            order = 0

        class _Template:
            rules = ""

            def __init__(self):
                self.sections = type("M", (), {"all": lambda self: [_Section()]})()

        result = tg.generate_document(PROVIDER, _Template(), "src")

        assert calls == []
        outcome = result["sections"]["visual"]
        assert outcome["status"] == "failed"
        assert "turned off" in outcome["error_text"]

    def test_the_other_sections_are_unaffected(self, monkeypatch):
        calls = []

        class _Section:
            def __init__(self, key, heading, blocks, prompt="p"):
                self.key = key
                self.heading = heading
                self.placeholder = ""
                self.prompt = prompt
                self.blocks = blocks
                self.source = "generated"
                self.order = 0

        class _Template:
            rules = ""

            def __init__(self, sections):
                self.sections = type("M", (), {"all": lambda self: sections})()

        def create(*_args, **_kwargs):
            calls.append(_args)
            message = type("M", (), {"content": json.dumps({"0": {"paragraphs": ["ok"]}})})()
            choice = type("C", (), {"message": message, "finish_reason": "stop"})()
            return type("R", (), {"choices": [choice]})()

        client = type(
            "Client", (), {"chat": type("Chat", (), {"completions": type("C", (), {"create": create})()})()}
        )()
        monkeypatch.setattr(tg, "_client", lambda provider: client)

        sections = [
            _Section("prose", "Prose", [{"type": "prose"}]),
            _Section("visual", "Visual", [{"type": "html"}], prompt=""),
        ]
        result = tg.generate_document(PROVIDER, _Template(sections), "src")

        assert len(calls) == 1
        assert result["sections"]["prose"]["status"] == "done"
        assert result["sections"]["visual"]["status"] == "failed"

    def test_schema_says_nothing_is_left_to_fill(self):
        section = {"prompt": "", "blocks": [{"type": "html"}]}
        assert tg._offered_blocks(section) == []
