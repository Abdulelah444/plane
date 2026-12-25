# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The copilot reports a template write from evidence (template fill 8/9).

On OWNIT-132 the copilot said the sections were "filled with typed tables,
request and record cards" when every card was blank, then, asked what went
wrong, named a tool and an argument it never used. The rules that prevent that
live in the system prompt; these tests keep them there.
"""

import pytest

from plane.utils import ai_copilot


@pytest.mark.unit
class TestTemplateWriteRules:
    def test_verified_wins_after_a_template_write(self):
        prompt = ai_copilot.SYSTEM_PROMPT
        assert "`verified`" in prompt
        # Never "filled" about a section with blank values.
        assert "blank values" in prompt

    def test_explaining_a_failure_separates_records_from_guesses(self):
        prompt = ai_copilot.SYSTEM_PROMPT
        assert "what went wrong" in prompt
        assert "guessing" in prompt or "guess" in prompt
        assert "argument you did not use" in prompt

    def test_a_recovered_section_is_not_reported_as_written(self):
        """Template fill 9/9: a section redrawn from its stored answer is not the model's."""
        prompt = ai_copilot.SYSTEM_PROMPT
        assert "recovered_from_saved" in prompt
        assert "regenerate_template_section" in prompt

    def test_a_skipped_section_is_never_reported_as_a_failure(self):
        """A section nobody asked for is skipped: `skipped`, never "failed"."""
        prompt = ai_copilot.SYSTEM_PROMPT
        assert "`skipped`" in prompt
        assert "skipped" in ai_copilot.RESUME_INSTRUCTION
        # The rule says what a skipped section is and that it is not a failure.
        start = prompt.index("`skipped` (and")
        rule = " ".join(prompt[start : start + 520].split())
        assert "never failed" in rule
        assert "never count them in" in rule

    def test_never_add_facts_to_a_source(self):
        prompt = ai_copilot.SYSTEM_PROMPT
        assert "Never add facts" in prompt

    def test_the_resume_instruction_leaves_room_for_partial_sections(self):
        resume = ai_copilot.RESUME_INSTRUCTION
        # Still short, but it names what is partial or failed as well as what landed.
        assert "partial" in resume
        assert "failed" in resume
        assert "one or two short sentences" not in resume

    def test_fill_guidance_covers_blank_sections_and_recovery(self):
        """The prompt must not claim `fill_empty_sections` only fills empties."""
        prompt = ai_copilot.SYSTEM_PROMPT
        assert "fill only the empty sections" not in prompt
        start = prompt.index("It fills the empty")
        rule = " ".join(prompt[start : start + 260].split())
        assert "still-blank (partial)" in rule
        assert "recovering a saved answer" in rule
        assert "leaves the rest of the description alone" in rule

    def test_the_prompt_did_not_bloat(self):
        # The rules are additions to a long prompt: keep them to a few lines.
        assert "Never add facts to a source" in ai_copilot.SYSTEM_PROMPT
        lines = [line for line in ai_copilot.SYSTEM_PROMPT.splitlines() if line.strip()]
        added = [
            line
            for line in lines
            if "`verified`" in line
            or "Never add facts" in line
            or "what went wrong" in line
            or "recovered_from_saved" in line
            or "saved_answer_still_blank" in line
        ]
        assert 1 <= len(added) <= 8
