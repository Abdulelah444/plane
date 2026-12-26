# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Caption hygiene: a step line never reads as "X: X", generically.

The coverage bridge between the server captions and the panel: ``_dedup_intent``
must never let an intent that merely repeats the resolved label double the
caption, and the banned generic "looking something up" must never be the result
of the store's caption fallback. The client half of that gate lives in
``apps/web/store/__tests__/copilot-tool-labels.test.ts``.
"""

import pytest

from plane.utils import ai_copilot
from plane.utils.copilot._helpers import INTENT_KEY


@pytest.mark.unit
class TestCaptionDoesNotRepeat:
    def test_intent_matching_the_label_collapses_to_one_line(self):
        # "Listing the projects" over "Listing projects" must not become
        # "Listing the projects: Listing projects".
        line = ai_copilot._with_intent("Listing projects", {INTENT_KEY: "Listing the projects"})
        assert line == "Listing projects"

    def test_intent_that_adds_a_reason_is_kept(self):
        # An intent with a reason the label does not state is "intent: target".
        line = ai_copilot._with_intent("Reading work items", {INTENT_KEY: "Checking the renewal terms"})
        assert line == "Checking the renewal terms: Reading work items"

    def test_no_intent_leaves_the_label_alone(self):
        assert ai_copilot._with_intent("Reading a page", {}) == "Reading a page"


@pytest.mark.unit
class TestIntentDedupIsSymmetric:
    def test_either_contains_the_other_collapses(self):
        assert ai_copilot._dedup_intent("Read pages", "Read pages") == "Read pages"
        assert ai_copilot._dedup_intent("read pages", "Read the pages") == "Read the pages"
        assert ":" not in ai_copilot._dedup_intent("Searching", "Searching for renewals")