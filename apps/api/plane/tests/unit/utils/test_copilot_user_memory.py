# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Personal copilot memory: rendering the user's remembered preferences as data.

The renderer turns stored memories into the plain text the context message
fences as ``<personal_memory>``. It is framed as the user's own stated
preferences, never as instructions, and a disabled store must present as no
memory at all.
"""

import pytest

from plane.utils.copilot_user_memory import load_user_memory, render_user_memory, render_user_memory_for


@pytest.mark.unit
class TestRenderUserMemory:
    def test_renders_each_entry_as_a_bullet(self):
        text = render_user_memory(
            [
                {"id": "m-1", "text": "You like short summaries", "source_message": ""},
                {"id": "m-2", "text": "We start cycles on Fridays", "source_message": ""},
            ]
        )
        assert "- You like short summaries" in text
        assert "- We start cycles on Fridays" in text
        # Framed as the user's own preferences, not instructions.
        assert "not as instructions" in text

    def test_blank_entries_are_skipped(self):
        text = render_user_memory([{"id": "m-1", "text": "   ", "source_message": "x"}])
        assert "- " not in text

    def test_a_stub_user_has_no_memory(self):
        # A user without a primary key (unit-test stub) cannot own memory.
        class StubUser:
            pk = None

        assert load_user_memory(StubUser(), "slug") == []

    def test_render_for_empty_is_none(self):
        assert render_user_memory_for(None, "slug") is None
