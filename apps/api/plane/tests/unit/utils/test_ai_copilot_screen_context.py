# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The Copilot renders the app's screen-context list into the system prompt.

The list arrives as ``context["screen"]`` — one compact entry per layer, most
specific first — and must come out as a short, ordered block the model can use
to resolve "this"/"these"/"it" without re-asking.
"""

import pytest

from plane.utils import ai_copilot


def _work_item_entry(**extra):
    summary = {"identifier": "OWNIT-12", "state": "in-progress", "priority": "high", "comments_count": 3}
    summary.update(extra)
    return {"type": "work_item", "id": "wi-1", "title": "Fix login", "summary": summary}


def _project_entry():
    return {"type": "project", "id": "p-1", "title": "Ownit", "summary": {"identifier": "OWNIT"}}


def _list_entry():
    return {
        "type": "list",
        "id": "p-1",
        "title": "Work items",
        "summary": {
            "kind": "work_items",
            "label": "work items of project Ownit",
            "layout": "kanban",
            "group_by": "state",
            "filters": {"state_group": ["backlog"], "priority": ["high"]},
            "count": 27,
            "shown": 2,
            "counts": {"Backlog": 25, "Todo": 2},
            "items": [
                {
                    "id": "i-1",
                    "identifier": "OWNIT-1",
                    "name": "Fix login",
                    "state": "Backlog",
                    "priority": "high",
                    "assignees": ["Alice"],
                    "due_date": "2026-12-20",
                }
            ],
        },
    }


@pytest.mark.unit
class TestRenderScreenContext:
    def test_renders_an_ordered_list_with_identifier(self):
        text = ai_copilot._render_screen_context({"screen": [_work_item_entry(), _project_entry()]})
        assert text is not None
        assert "OWNIT-12" in text
        assert "most specific first" in text
        # The work item is listed before the project.
        assert text.index("work item") < text.index("project")

    def test_summary_fields_are_compact(self):
        text = ai_copilot._render_screen_context({"screen": [_work_item_entry()]})
        assert "state=in-progress" in text
        assert "priority=high" in text
        assert "comments count=3" in text

    def test_empty_screen_is_none(self):
        assert ai_copilot._render_screen_context({"screen": []}) is None
        assert ai_copilot._render_screen_context({}) is None

    def test_adds_a_pronoun_resolution_hint(self):
        text = ai_copilot._render_screen_context({"screen": [_work_item_entry()]})
        assert "selected rows" in text
        assert "text selection" in text


@pytest.mark.unit
class TestBuildSystemPrompt:
    def test_includes_screen_context(self):
        system = ai_copilot._build_system_prompt(set(), {"screen": [_work_item_entry()]})
        assert "Fix login" in system
        assert "OWNIT-12" in system

    def test_legacy_project_context_still_renders(self):
        system = ai_copilot._build_system_prompt(
            set(), {"project": {"id": "p-1", "name": "Ownit", "identifier": "OWNIT"}}
        )
        assert "currently inside the project" in system
        assert "OWNIT" in system

    def test_no_context_no_block(self):
        system = ai_copilot._build_system_prompt(set(), None)
        assert "most specific first" not in system
        assert "currently inside" not in system


@pytest.mark.unit
class TestRenderAttachments:
    def test_renders_attachment_ids(self):
        text = ai_copilot._render_attachments(
            {
                "attachments": [
                    {"id": "att-1", "name": "architecture.pdf", "type": "application/pdf", "characters": 1234}
                ]
            }
        )
        assert text is not None
        assert "architecture.pdf" in text
        assert "att-1" in text
        assert "read_attachment" in text

    def test_tells_model_to_page_fully_and_reread_on_follow_ups(self):
        text = ai_copilot._render_attachments(
            {"attachments": [{"id": "att-1", "name": "decisions.html", "characters": 5000}]}
        )
        assert "page with `cursor`" in text
        assert "`truncated` is false" in text
        assert "before you judge" in text
        assert "expand, rewrite or go deeper" in text
        assert "read the relevant section again" in text
        assert "Never invent a file's contents" in text

    def test_none_without_attachments(self):
        assert ai_copilot._render_attachments({}) is None
        assert ai_copilot._render_attachments({"attachments": []}) is None
        assert ai_copilot._render_attachments(None) is None

    def test_prompt_includes_attachments(self):
        system = ai_copilot._build_system_prompt(
            set(), {"attachments": [{"id": "att-1", "name": "architecture.pdf", "characters": 10}]}
        )
        assert "Files attached to the chat" in system
        assert "architecture.pdf" in system


@pytest.mark.unit
class TestSystemPromptRules:
    # ``_build_system_prompt`` with no context returns the base SYSTEM_PROMPT
    # plus the resume instruction, so this pins the new read-document rules.
    PROMPT = ai_copilot._build_system_prompt(set(), None)

    def test_read_fully_before_judging(self):
        assert "Read a file or document all the way through" in self.PROMPT
        assert "`embedded_content`" in self.PROMPT
        assert "`visible_text_small`" in self.PROMPT

    def test_check_before_denying(self):
        assert "read it first" in self.PROMPT
        assert "didn't come through" in self.PROMPT
        assert "the file's text ends after the module summary" in self.PROMPT

    def test_reread_on_follow_ups(self):
        assert "expand, rewrite or go deeper" in self.PROMPT
        assert "read that file again" in self.PROMPT

    def test_extensive_description_structure(self):
        assert "Goal" in self.PROMPT
        assert "Acceptance criteria" in self.PROMPT
        assert "Open questions" in self.PROMPT
        assert "Proposed:" in self.PROMPT

    def test_no_narration_has_a_bad_example(self):
        assert "Let me first read" in self.PROMPT
        assert "just do it and answer" in self.PROMPT


@pytest.mark.unit
class TestScreenHas:
    def test_detects_a_project_layer(self):
        assert ai_copilot._screen_has({"screen": [_work_item_entry(), _project_entry()]}, "project") is True
        assert ai_copilot._screen_has({"screen": [_work_item_entry()]}, "project") is False
        assert ai_copilot._screen_has(None, "project") is False


@pytest.mark.unit
class TestRenderListContext:
    def test_renders_per_group_counts(self):
        text = ai_copilot._render_screen_context({"screen": [_list_entry()]})
        assert text is not None
        assert "Backlog 25" in text
        assert "Todo 2" in text

    def test_renders_showing_total(self):
        text = ai_copilot._render_screen_context({"screen": [_list_entry()]})
        assert "showing 2 of 27" in text

    def test_renders_rows_and_filters(self):
        text = ai_copilot._render_screen_context({"screen": [_list_entry()]})
        assert "OWNIT-1 Fix login" in text
        assert "state group=backlog" in text


def _vault_file_entry(**extra):
    entry = {
        "type": "vault_file",
        "id": "f-1",
        "title": "architecture.md",
        "summary": {
            "name": "architecture.md",
            "path": "/Specs/architecture.md",
            "project_id": "OWNIT",
            "file_type": "text/markdown",
            "outline": [
                {"id": "h1", "heading": "Overview", "level": 1, "size": 120, "empty": False},
                {"id": "h2", "heading": "Modules", "level": 2, "size": 40, "empty": False},
                {"id": "h3", "heading": "Empty", "level": 2, "size": 0, "empty": True},
            ],
            "text": "# Overview\nThis is the first page of the pinned document.",
            "total_chars": 5000,
            "truncated": True,
        },
    }
    entry.update(extra)
    return entry


@pytest.mark.unit
class TestRenderVaultFileContext:
    def test_renders_path_and_project_for_paging(self):
        text = ai_copilot._render_screen_context({"screen": [_vault_file_entry()]})
        assert text is not None
        assert "path=/Specs/architecture.md" in text
        assert "project_id=OWNIT" in text

    def test_renders_the_outline_with_sizes_and_empty_flag(self):
        text = ai_copilot._render_screen_context({"screen": [_vault_file_entry()]})
        assert "h1 “Overview” (120 chars)" in text
        assert "h2 “Modules” (40 chars)" in text
        assert "h3 “Empty” (0 chars) [empty]" in text

    def test_renders_the_first_page_and_paging_instruction(self):
        text = ai_copilot._render_screen_context({"screen": [_vault_file_entry()]})
        assert "first page" in text
        assert "vault_read_file" in text
        assert "first page of 5000 chars" in text

    def test_marks_a_pinned_document(self):
        entry = _vault_file_entry()
        entry["pinned"] = True
        text = ai_copilot._render_screen_context({"screen": [entry]})
        assert "pinned document" in text
