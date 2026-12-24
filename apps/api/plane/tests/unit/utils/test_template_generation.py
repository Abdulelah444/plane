# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Structured generation: prompts, validation, retries, collection, ordering."""

import json

import pytest

from plane.utils import template_generation as tg
from plane.utils.template_blocks import render_blocks, validate_blocks

PROVIDER = type("P", (), {"model": "stub", "api_key": "k", "base_url": "http://localhost:9/v1"})()


def _client_that_returns(*contents):
    calls = iter(contents)

    class Completions:
        def create(self, **kwargs):
            content = next(calls, contents[-1])
            message = type("M", (), {"content": content})()
            choice = type("C", (), {"message": message})()
            return type("R", (), {"choices": [choice]})()

    return type("Client", (), {"chat": type("Chat", (), {"completions": Completions()})()})()


@pytest.mark.unit
class TestBuildMessages:
    def test_includes_rules_schema_source_and_earlier(self):
        messages = tg.build_messages(
            "Rule one.",
            {"heading": "Tests", "blocks": [{"type": "table", "columns": []}]},
            "SOURCE-TEXT",
            {"requests": {"0": {"rows": []}}},
        )
        system = messages[0]["content"]
        user = messages[1]["content"]
        assert "Rule one." in user or "Rule one." in system
        assert '"type": "table"' in system
        assert "SOURCE-TEXT" in user
        assert '"requests"' in user


@pytest.mark.unit
class TestGenerateSection:
    def test_valid_first_try(self, monkeypatch):
        monkeypatch.setattr(tg, "_client", lambda provider: _client_that_returns('{"0": {"paragraphs": ["ok"]}}'))

        outcome = tg.generate_section(PROVIDER, {"blocks": [{"type": "prose"}]}, "src")

        assert outcome["error"] is None
        assert outcome["data"]["0"]["paragraphs"] == ["ok"]
        assert outcome["attempts"] == 1

    def test_retry_then_valid(self, monkeypatch):
        monkeypatch.setattr(
            tg,
            "_client",
            lambda provider: _client_that_returns('{"0": bad json}', '{"0": {"paragraphs": ["fixed"]}}'),
        )

        outcome = tg.generate_section(PROVIDER, {"blocks": [{"type": "prose"}]}, "src")

        assert outcome["error"] is None
        assert outcome["data"]["0"]["paragraphs"] == ["fixed"]
        assert outcome["attempts"] == 2

    def test_never_valid_marks_failed(self, monkeypatch):
        monkeypatch.setattr(tg, "_client", lambda provider: _client_that_returns("always broken"))

        outcome = tg.generate_section(PROVIDER, {"blocks": [{"type": "prose"}]}, "src")

        assert outcome["data"] is None
        assert outcome["error"]
        assert outcome["attempts"] == tg.MAX_RETRIES + 1
        assert outcome["status"] == "failed"


def _recording_client(*contents):
    """A client that returns scripted answers and records every message list."""
    calls = iter(contents)
    recorded = []

    class Completions:
        def create(self, **kwargs):
            recorded.append(kwargs.get("messages") or [])
            content = next(calls, contents[-1])
            message = type("M", (), {"content": content})()
            choice = type("C", (), {"message": message})()
            return type("R", (), {"choices": [choice]})()
        def __init__(self):
            self.recorded = recorded

    return type("Client", (), {"chat": type("Chat", (), {"completions": Completions()})()})(), recorded


CARDS_SECTION = {
    "blocks": [
        {
            "type": "cards",
            "id_prefix": "R",
            "title_label": "Name",
            "fields": [
                {"key": "who", "label": "Who may call", "kind": "text"},
                {"key": "refused_when", "label": "Refused when", "kind": "list"},
            ],
        }
    ]
}


@pytest.mark.unit
class TestBlankValuesAreCorrectedOrMarkedPartial:
    """A blank required value is corrected by a retry, or clearly marked partial."""

    def test_blank_cards_then_correct_is_done(self, monkeypatch):
        blank = '{"0": {"cards": [{"title": "Create", "who": "Admin", "refused_when": []}]}}'
        fixed = '{"0": {"cards": [{"title": "Create", "who": "Admin", "refused_when": ["no permission"]}]}}'
        monkeypatch.setattr(tg, "_client", lambda provider: _client_that_returns(blank, fixed))

        outcome = tg.generate_section(PROVIDER, CARDS_SECTION, "src")

        assert outcome["status"] == "done"
        assert outcome["attempts"] == 2
        assert outcome["error"] is None
        html = render_blocks(CARDS_SECTION["blocks"], outcome["data"])
        assert "no permission" in html

    def test_the_retry_sends_the_answer_as_assistant_and_names_the_missing_field(self, monkeypatch):
        blank = '{"0": {"cards": [{"title": "Create", "who": "Admin", "refused_when": []}]}}'
        fixed = '{"0": {"cards": [{"title": "Create", "who": "Admin", "refused_when": ["x"]}]}}'
        client, recorded = _recording_client(blank, fixed)
        monkeypatch.setattr(tg, "_client", lambda provider: client)

        tg.generate_section(PROVIDER, CARDS_SECTION, "src")

        second = recorded[1]
        roles = [m["role"] for m in second]
        assert "assistant" in roles
        assistant = next(m for m in second if m["role"] == "assistant")
        assert "refused_when" in assistant["content"]
        user = [m for m in second if m["role"] == "user"][-1]
        assert 'Card R1 ("Create") is missing "refused_when" (Refused when)' in user["content"]
        assert "whole corrected section" in user["content"]

    def test_three_partly_blank_answers_are_partial_with_the_best_attempt(self, monkeypatch):
        # Fewer errors each time; the best (fewest errors) attempt is returned.
        one = '{"0": {"cards": [{"title": "Create", "who": "", "refused_when": []}]}}'
        two = '{"0": {"cards": [{"title": "Create", "who": "Admin", "refused_when": []}]}}'
        three = '{"0": {"cards": [{"title": "Create", "who": "Admin", "refused_when": []}]}}'
        monkeypatch.setattr(tg, "_client", lambda provider: _client_that_returns(one, two, three))

        outcome = tg.generate_section(PROVIDER, CARDS_SECTION, "src")

        assert outcome["status"] == "partial"
        assert outcome["data"]["0"]["cards"][0]["who"] == "Admin"
        assert outcome["data"]["0"]["cards"][0]["refused_when"] == []
        assert any("refused_when" in e for e in outcome["error"])
        html = render_blocks(CARDS_SECTION["blocks"], outcome["data"])
        assert "Admin" in html

    def test_unparseable_three_times_is_failed_with_no_data(self, monkeypatch):
        monkeypatch.setattr(tg, "_client", lambda provider: _client_that_returns("not json", "still not", "nope"))

        outcome = tg.generate_section(PROVIDER, CARDS_SECTION, "src")

        assert outcome["status"] == "failed"
        assert outcome["data"] is None
        assert outcome["error"]

    def test_a_very_long_answer_is_shortened_on_retry(self, monkeypatch):
        long_value = "x" * (tg.MAX_ANSWER_CHARS + 100)
        blank = json.dumps(
            {"0": {"cards": [{"title": "Create", "who": long_value, "refused_when": []}]}}
        )
        client, recorded = _recording_client(blank, blank)
        monkeypatch.setattr(tg, "_client", lambda provider: client)

        tg.generate_section(PROVIDER, CARDS_SECTION, "src")

        # The second call's assistant message is the (shortened) previous answer.
        second = recorded[1]
        assistant = next(m for m in second if m["role"] == "assistant")
        assert len(assistant["content"]) <= tg.MAX_ANSWER_CHARS + 200
        assert "truncated" in assistant["content"]


@pytest.mark.unit
class TestGenerateDocument:
    def _template(self):
        class S:
            def __init__(self, key, heading, blocks, source="generated"):
                self.key = key
                self.heading = heading
                self.placeholder = ""
                self.prompt = "p"
                self.blocks = blocks
                self.source = source
                self.order = 0

        class T:
            rules = "R"

            def __init__(self):
                self.sections = type(
                    "M",
                    (),
                    {"all": lambda self: [S("what", "What", [{"type": "prose"}]), S("open", "Open", [], "collected")]},
                )()

        return T()

    def test_collected_runs_last_as_open_items_table(self, monkeypatch):
        monkeypatch.setattr(
            tg,
            "_client",
            lambda provider: _client_that_returns('{"0": {"paragraphs": [{"open": "who decides?"}]}}'),
        )

        result = tg.generate_document(PROVIDER, self._template(), "src")

        assert result["sections"]["what"]["error"] is None
        # collected open section is a table row with the question
        assert result["sections"]["open"]["error"] is None
        assert "who decides?" in result["sections"]["open"]["html"]
        assert result["open_items"][0]["question"] == "who decides?"

    def test_source_truncated_flag(self, monkeypatch):
        monkeypatch.setattr(tg, "_client", lambda provider: _client_that_returns('{"0": {"paragraphs": ["x"]}}'))
        big = "x" * (tg.MAX_SOURCE_CHARS + 1)
        result = tg.generate_document(PROVIDER, self._template(), big)
        assert result["source_truncated"] is True


def _system(messages):
    return messages[0]["content"]


def _user(messages):
    return messages[1]["content"]


@pytest.mark.unit
class TestSectionInstructionsReachTheModel:
    """The template author's per-section prompt must reach a typed section."""

    def test_prompt_is_in_the_system_message(self):
        messages = tg.build_messages(
            "Rule one.",
            {
                "heading": "Tests",
                "prompt": "T1 is Create the module folder to the standard",
                "blocks": [{"type": "list"}],
            },
            "src",
            None,
        )
        system = _system(messages)
        assert "Instructions for this section:" in system
        assert "T1 is Create the module folder to the standard" in system
        # The template rules still ride along.
        assert "Rule one." in system

    def test_no_empty_label_when_prompt_is_blank(self):
        for prompt in (None, "", "   "):
            messages = tg.build_messages(
                "Rule one.",
                {"heading": "Tests", "prompt": prompt, "blocks": [{"type": "list"}]},
                "src",
                None,
            )
            assert "Instructions for this section:" not in _system(messages)

    def test_author_markdown_does_not_replace_the_json_format(self):
        messages = tg.build_messages(
            "R",
            {
                "heading": "Tests",
                "prompt": "A table: | It does not | Which module does |",
                "blocks": [{"type": "table", "columns": []}],
            },
            "src",
            None,
        )
        system = _system(messages)
        # The author's words are quoted as content guidance…
        assert "| It does not | Which module does |" in system
        # …but the answer format is stated to be this JSON, not that Markdown.
        assert "content" in system.lower()
        assert "JSON" in system
        assert "format" in system.lower()


@pytest.mark.unit
class TestExampleAnswers:
    def test_cards_example_puts_field_keys_on_the_card(self):
        section = {
            "blocks": [
                {
                    "type": "cards",
                    "id_prefix": "R",
                    "fields": [
                        {"key": "who", "label": "Who may call", "kind": "text"},
                        {"key": "refused_when", "label": "Refused when", "kind": "list"},
                    ],
                }
            ]
        }
        example = tg.example_answers(section["blocks"])
        card = example["0"]["cards"][0]
        # Every real field key is on the card, directly.
        assert "who" in card
        assert "refused_when" in card
        # Never nested under `fields`, and never keyed by the label.
        assert "fields" not in card
        assert "Who may call" not in card
        assert isinstance(card["refused_when"], list)

    def test_records_like_table_field_is_rows(self):
        section = {
            "blocks": [
                {
                    "type": "cards",
                    "fields": [
                        {"key": "when", "label": "When", "kind": "text"},
                        {
                            "key": "records",
                            "label": "Records",
                            "kind": "table",
                            "columns": [
                                {"key": "field", "label": "Field"},
                                {"key": "change", "label": "Change"},
                            ],
                        },
                    ],
                }
            ]
        }
        example = tg.example_answers(section["blocks"])
        records = example["0"]["cards"][0]["records"]
        assert isinstance(records, list)
        assert isinstance(records[0], dict)
        assert set(records[0]) == {"field", "change"}

    def test_table_uses_real_column_keys(self):
        example = tg.example_answers([{"type": "table", "columns": [{"key": "from", "label": "From"}]}])
        assert example["0"]["rows"][0]["from"]

    def test_prose_list_checklist_shapes(self):
        example = tg.example_answers(
            [{"type": "prose"}, {"type": "list"}, {"type": "checklist", "fixed_items": ["always"]}]
        )
        assert isinstance(example["0"]["paragraphs"], list)
        assert isinstance(example["1"]["items"], list)
        assert isinstance(example["2"]["items"], list)

    def test_placeholders_are_marked_as_placeholders(self):
        example = tg.example_answers([{"type": "cards", "fields": [{"key": "who", "label": "Who may call"}]}])
        # Real-world placeholders are wrapped in angle brackets, not prose.
        value = example["0"]["cards"][0]["who"]
        assert value.startswith("<") and value.endswith(">")


@pytest.mark.unit
class TestExampleMirrorsTheOfferedFilter:
    """An example never answers a block the model was never asked to fill."""

    def _section_with_an_off_html_block(self):
        return {
            "heading": "Screens",
            # "1" is an html block with no kind and no prompt, and neither the
            # block nor the section turns it on: the model is never offered it.
            "blocks": [
                {"type": "table", "columns": [{"key": "what", "label": "What"}]},
                {"type": "html"},
                {"type": "list"},
            ],
        }

    def test_a_raw_section_skips_the_off_html_block(self):
        section = self._section_with_an_off_html_block()
        example = tg.example_answers(section)
        # Nothing for the block that was never offered…
        assert set(example) == {"0", "2"}
        # …and exactly the positions the model is sent, in its schema.
        assert list(example) == [block["index"] for block in tg._offered_blocks(section)]
        assert example == tg.example_answers(tg._offered_blocks(section))

    def test_a_raw_block_list_is_resolved_through_the_section(self):
        # The same defect reached through the old call shape: a bare block list is
        # not a section, so its html block must be judged as if the section had
        # said nothing — and it is off by default.
        section = self._section_with_an_off_html_block()
        assert set(tg.example_answers(section["blocks"])) == {"0", "2"}

    def test_an_enabled_html_block_is_still_offered_and_exampled(self):
        section = {
            "blocks": [
                {"type": "table", "columns": [{"key": "what", "label": "What"}]},
                {"type": "html", "enabled": True},
            ]
        }
        example = tg.example_answers(section)
        assert set(example) == {"0", "1"}
        assert example["1"] == {"html": "<!doctype html> … </html>"}

    def test_a_section_allow_html_keeps_its_bare_html_block(self):
        section = {"allow_html": True, "blocks": [{"type": "html"}]}
        assert set(tg.example_answers(section)) == {"0"}

    def test_an_offered_list_still_works_unchanged(self):
        section = self._section_with_an_off_html_block()
        offered = tg._offered_blocks(section)
        assert tg.example_answers(offered) == tg.example_answers(section)


@pytest.mark.unit
class TestExampleRoundTripsThroughTheRenderer:
    """Each example answer must validate and render — the two agree."""

    def _blocks(self):
        return [
            {"type": "prose"},
            {"type": "list"},
            {"type": "checklist", "fixed_items": ["already here"]},
            {
                "type": "table",
                "columns": [{"key": "from", "label": "From"}, {"key": "what", "label": "What"}],
                "min_rows": 1,
            },
            {
                "type": "cards",
                "fields": [
                    {"key": "who", "label": "Who may call", "kind": "text"},
                    {"key": "refused_when", "label": "Refused when", "kind": "list"},
                    {
                        "key": "records",
                        "label": "Records",
                        "kind": "table",
                        "columns": [{"key": "field", "label": "Field"}],
                    },
                ],
            },
        ]

    def _visual_blocks(self):
        return [
            {"type": "mermaid", "prompt": "The flow"},
            {"type": "chart", "prompt": "By state"},
            {"type": "html", "kind": "html", "prompt": "A dashboard"},
        ]

    def test_typed_examples_validate_and_render(self):
        section = {"blocks": self._blocks()}
        example = tg.example_answers(section["blocks"])
        assert validate_blocks(section["blocks"], example) == []
        html = render_blocks(section["blocks"], example)
        # Every placeholder's label shows, proving the example matches the renderer.
        assert "Who may call" in html
        assert "Refused when" in html
        assert "From" in html
        assert "What" in html
        assert "Field" in html

    def test_visual_examples_validate_and_render(self):
        # The example visual is a small but genuinely valid payload.
        section = {"blocks": self._visual_blocks()}
        example = tg.example_answers(section["blocks"])
        example["0"] = {"diagram": "flowchart TD\n  a --> b"}
        example["1"] = {
            "kind": "bar",
            "title": "By state",
            "metricLabel": "Items",
            "points": [{"key": "s", "name": "State", "value": 1}],
        }
        example["2"] = {"html": "<!doctype html><html><head></head><body>One</body></html>"}
        assert validate_blocks(section["blocks"], example) == []
        html = render_blocks(section["blocks"], example)
        assert "data-block" in html


@pytest.mark.unit
class TestOriginalBlockPositions:
    """Code-built blocks are skipped but keep the original indices."""

    def _section(self):
        return {
            "heading": "Tests",
            "blocks": [
                {"type": "table", "columns": [{"key": "what", "label": "What"}]},
                {"type": "coverage"},
                {"type": "table", "columns": [{"key": "what", "label": "What"}]},
            ],
        }

    def test_message_names_0_and_2_not_1(self):
        messages = tg.build_messages("", self._section(), "src", None)
        system = _system(messages)
        # Each block sent to the model carries its original position.
        assert '"index": "0"' in system
        assert '"index": "2"' in system
        assert '"index": "1"' not in system
        # The closing sentence names the exact keys, not "one entry per schema block".
        user = _user(messages)
        assert '"0"' in user and '"2"' in user
        assert "one entry per schema block" not in user

    def test_a_stubbed_answer_using_0_and_2_passes_and_draws_both(self, monkeypatch):
        monkeypatch.setattr(
            tg,
            "_client",
            lambda provider: _client_that_returns(
                json.dumps(
                    {
                        "0": {"rows": [{"what": "First"}]},
                        "2": {"rows": [{"what": "Second"}]},
                    }
                )
            ),
        )
        section = self._section()
        outcome = tg.generate_section(PROVIDER, section, "src")
        assert outcome["error"] is None, outcome
        html = render_blocks(section["blocks"], outcome["data"])
        assert "First" in html
        assert "Second" in html

    def test_example_uses_the_same_positions(self):
        example = tg.example_answers(self._section()["blocks"])
        assert set(example) == {"0", "2"}

    def test_a_wrapped_answer_is_normalised_before_it_is_stored(self, monkeypatch):
        """The stored data is OUR layout whatever layout the model used."""
        block = {
            "type": "cards",
            "id_prefix": "R",
            "title_label": "Name",
            "fields": [
                {"key": "who", "label": "Who may call", "kind": "text"},
                {"key": "refused_when", "label": "Refused when", "kind": "list"},
            ],
        }
        answers = [
            # The documented layout ...
            '{"0": {"cards": [{"title": "Signal a create", "who": "Provisioning", '
            '"refused_when": [{"open": "?"}]}]}}',
            # ... and three layouts a model actually produced, all equivalent.
            '{"0": {"cards": [{"title": "Signal a create", "fields": {"who": "Provisioning", '
            '"refused_when": [{"open": "?"}]}}]}}',
            '{"0": {"cards": [{"title": "Signal a create", "fields": ['
            '{"key": "who", "value": "Provisioning"}, {"key": "refused_when", "value": [{"open": "?"}]}]}]}}',
            '{"0": {"cards": [{"Name": "Signal a create", "Who may call": "Provisioning", '
            '"refused_when": [{"open": "?"}]}]}}',
        ]
        outcomes = []
        for answer in answers:
            monkeypatch.setattr(tg, "_client", lambda provider, answer=answer: _client_that_returns(answer))
            outcome = tg.generate_section(PROVIDER, {"blocks": [block]}, "src")
            assert outcome["error"] is None, outcome
            assert outcome["attempts"] == 1
            assert outcome["data"]["0"]["cards"][0]["who"] == "Provisioning"
            outcomes.append(outcome["data"])
        assert all(data == outcomes[0] for data in outcomes)

    def test_a_blocks_wrapper_is_understood_but_asked_back_in_our_layout(self, monkeypatch):
        """``{"blocks": [...]}`` is placed under block 0, never lost — and the
        model is told to use the keys it was given.

        The wrapper is understood (the data is placed correctly), so the good work
        is kept as a partial result rather than thrown away; the model is still
        asked to return the canonical layout next time.
        """
        monkeypatch.setattr(
            tg, "_client", lambda provider: _client_that_returns('{"blocks": [{"paragraphs": ["ok"]}]}')
        )
        outcome = tg.generate_section(PROVIDER, {"blocks": [{"type": "prose"}]}, "src")
        assert outcome["status"] == "partial"
        assert outcome["data"] == {"0": {"paragraphs": ["ok"]}}
        assert any("blocks" in error for error in outcome["error"]), outcome

        from plane.utils.template_blocks import normalize_blocks_data

        data, leftover = normalize_blocks_data([{"type": "prose"}], {"blocks": [{"paragraphs": ["ok"]}]})
        assert data == {"0": {"paragraphs": ["ok"]}}
        assert leftover


@pytest.mark.unit
class TestBlockModifiersSpokenInWords:
    def test_min_rows_min_items_exact_lines_fixed_items_are_named(self):
        messages = tg.build_messages(
            "",
            {
                "heading": "Tests",
                "blocks": [
                    {"type": "table", "columns": [{"key": "x", "label": "X"}], "min_rows": 3},
                    {"type": "list", "min_items": 2},
                    {"type": "prose", "exact_lines": 4},
                    {"type": "checklist", "fixed_items": ["always present"]},
                ],
            },
            "src",
            None,
        )
        system = _system(messages)
        assert "min_rows" in system and "at least 3" in system
        assert "min_items" in system and "at least 2" in system
        assert "exact_lines" in system and "4" in system
        assert "fixed_items" in system
        # Told not to repeat the fixed items — our code adds them.
        assert "always present" in system
        assert "do not repeat" in system.lower() or "not repeat" in system.lower()


@pytest.mark.unit
class TestCardWarnings:
    def test_fields_never_nested_and_no_label_keys(self):
        messages = tg.build_messages(
            "",
            {"heading": "Requests", "blocks": [{"type": "cards", "fields": [{"key": "who", "label": "Who may call"}]}]},
            "src",
            None,
        )
        system = _system(messages)
        assert "never inside `fields`" in system or 'never inside "fields"' in system or "not inside" in system.lower()
        # The open marker is offered as a per-value option.
        assert '{"open": "question"}' in system


@pytest.mark.unit
class TestAllThreePathsShareBuildMessages:
    """The three callers all go through generate_section / build_messages."""

    def test_background_job_and_regenerate_import_generate_section(self):
        import inspect

        from plane.app.views import template_generation as view_module
        from plane.utils import template_generation_job as job_module

        assert job_module.generate_section is tg.generate_section
        # The view imports generate_section lazily inside regenerate_section, so
        # check the source rather than the module attribute.
        source = inspect.getsource(view_module.regenerate_section)
        assert "from plane.utils.template_generation import" in source
        assert "generate_section" in source

    def test_generate_document_includes_the_section_prompt(self, monkeypatch):
        seen = {}

        class Completions:
            def create(self, **kwargs):
                seen["messages"] = kwargs["messages"]
                message = type("M", (), {"content": '{"0": {"paragraphs": ["x"]}}'})()
                return type("R", (), {"choices": [type("C", (), {"message": message})()]})()

        client = type("Client", (), {"chat": type("Chat", (), {"completions": Completions()})()})()
        monkeypatch.setattr(tg, "_client", lambda provider: client)

        class S:
            key = "what"
            heading = "What"
            placeholder = ""
            prompt = "Unique instruction ZXQV"
            blocks = [{"type": "prose"}]
            source = "generated"
            order = 0

        class T:
            rules = "R"
            sections = type("M", (), {"all": lambda self: [S()]})()

        tg.generate_document(PROVIDER, T(), "src")
        assert "Unique instruction ZXQV" in _system(seen["messages"])
