# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The chat export keeps every character: long results are collapsible, never cut."""

import pytest

from plane.utils.copilot_transcript import _json_block


@pytest.mark.unit
class TestJsonBlock:
    def test_a_short_result_is_untouched(self):
        assert _json_block({"a": 1}) == '{\n  "a": 1\n}'

    def test_a_long_result_is_kept_whole_inside_details(self):
        value = {"text": "x" * 10_000}
        rendered = _json_block(value)
        # The full text survives, not a truncated slice.
        assert "x" * 10_000 in rendered
        # It is wrapped in a collapsible section with a size summary.
        assert rendered.startswith("<details>")
        assert "<summary>" in rendered
        assert rendered.endswith("</details>")
        # The summary states the size, never a mid-word cut.
        assert "characters" in rendered

    def test_a_long_result_is_not_truncated_mid_word(self):
        value = {"text": "word " * 2_000}
        rendered = _json_block(value)
        assert "word " * 2_000 in rendered
        assert "truncated" not in rendered
