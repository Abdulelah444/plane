# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Conversation budgeting: token estimates, window detection and folding."""

from types import SimpleNamespace

import pytest

from plane.utils.copilot_context import (
    DEFAULT_CONTEXT_WINDOW,
    plan_context,
    context_budget_problem,
    conversation_budget,
    context_window_for,
    estimate_messages_tokens,
    estimate_tokens,
    fold_new_messages,
    memory_char_budget,
    minimum_window_tokens,
    reserve_tokens,
    summarise_conversation,
)


@pytest.mark.unit
class TestEstimateTokens:
    def test_empty_is_zero(self):
        assert estimate_tokens("") == 0
        assert estimate_tokens(None) == 0

    def test_longer_text_estimates_more_tokens(self):
        assert estimate_tokens("a" * 40) > estimate_tokens("a" * 4)

    def test_non_ascii_counts_more_than_ascii_per_character(self):
        # A CJK string is around one token per character under the fallback, so
        # the same character count yields more tokens than dense ASCII.
        assert estimate_tokens("字" * 20) >= estimate_tokens("a" * 20)

    def test_estimate_messages_tokens_includes_summary(self):
        messages = [{"role": "user", "content": "hello"}]
        base = estimate_messages_tokens(messages, summary="")
        with_summary = estimate_messages_tokens(messages, summary="a long running summary")
        assert with_summary > base


@pytest.mark.unit
class TestContextWindow:
    def test_provider_configuration_wins(self):
        provider = SimpleNamespace(context_window=4_096, model="gpt-4o")
        assert context_window_for(provider) == 4_096

    def test_model_name_is_matched(self):
        provider = SimpleNamespace(context_window=None, model="gpt-4o-mini")
        assert context_window_for(provider) == 128_000

    def test_default_used_when_unknown(self):
        provider = SimpleNamespace(context_window=None, model="some-silly-model")
        assert context_window_for(provider) == DEFAULT_CONTEXT_WINDOW

    def test_budget_reserves_the_prompt_and_tools(self):
        provider = SimpleNamespace(context_window=32_000, model="gpt-4o")
        assert conversation_budget(provider) == 32_000 - reserve_tokens(provider)
        # The reserve is what the prompt really needs, not a flat huge constant.
        assert 0 < reserve_tokens(provider) < 32_000 // 2

    def test_budget_follows_the_model_window(self):
        small = SimpleNamespace(context_window=16_000, model="gpt-4o")
        large = SimpleNamespace(context_window=128_000, model="gpt-4o")
        assert conversation_budget(small) < conversation_budget(large)
        assert conversation_budget(small) >= 2_000

    def test_budget_never_goes_non_positive(self):
        provider = SimpleNamespace(context_window=1_000, model="x")
        assert conversation_budget(provider) >= 1

    def test_a_model_too_small_says_so_with_the_numbers(self):
        too_small = SimpleNamespace(context_window=8_192, model="gpt-4")
        problem = context_budget_problem(too_small)
        assert problem is not None
        assert "8,192" in problem
        assert f"{minimum_window_tokens():,}" in problem
        assert "context window" in problem.lower()

        fine = SimpleNamespace(context_window=16_000, model="gpt-4o")
        assert context_budget_problem(fine) is None


@pytest.mark.unit
class TestPlanContext:
    def _messages(self, n, size=400):
        return [{"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i} " + "x" * size} for i in range(n)]

    def test_under_budget_keeps_everything(self):
        messages = self._messages(3)
        plan = plan_context(messages, budget=estimate_messages_tokens(messages))
        assert plan.messages == messages
        assert plan.folded == []
        assert plan.needs_summary is False

    def test_over_budget_folds_oldest_and_keeps_recent(self):
        messages = self._messages(10)
        budget = estimate_messages_tokens(messages[-3:])
        plan = plan_context(messages, budget=budget)
        assert len(plan.folded) > 0
        assert plan.messages[-1] == messages[-1]
        # The plan's own token estimate stays within budget.
        assert plan.total_tokens <= budget
        assert plan.needs_summary is True

    def test_newest_message_is_always_kept(self):
        messages = self._messages(5)
        plan = plan_context(messages, budget=1)
        assert plan.messages == [messages[-1]]
        assert plan.folded == messages[:-1]

    def test_existing_summary_is_reused_when_it_covers_the_fold(self):
        messages = self._messages(8)
        budget = estimate_messages_tokens(messages[-2:], summary="summary so far")
        plan = plan_context(messages, summary="summary so far", summary_count=6, budget=budget)
        # Six messages already summarised, so the fold of five needs no new work.
        assert plan.needs_summary is False

    def test_summary_extends_coverage_monotonically(self):
        messages = self._messages(6)
        budget = estimate_messages_tokens(messages[-1:])
        plan = plan_context(messages, summary_count=2, budget=budget)
        assert plan.summary_count >= 2
        assert plan.summary_count == 5  # six messages, newest kept


@pytest.mark.unit
class TestFoldNewMessages:
    def test_returns_only_the_not_yet_covered_slice(self):
        messages = [{"role": "user", "content": f"m{i}"} for i in range(6)]
        assert fold_new_messages(messages, 4, 5) == messages[4:5]

    def test_returns_empty_when_nothing_new(self):
        messages = [{"role": "user", "content": f"m{i}"} for i in range(6)]
        assert fold_new_messages(messages, 4, 4) == []
        assert fold_new_messages(messages, 5, 3) == []


@pytest.mark.unit
class TestSummariseConversation:
    def _client(self, content):
        class _Msg:
            def __init__(self, c):
                self.content = c

        class _Choice:
            def __init__(self, c):
                self.message = _Msg(c)

        class _Response:
            def __init__(self, c):
                self.choices = [_Choice(c)]

        class _Completions:
            def __init__(self, content):
                self.content = content
                self.calls = []

            def create(self, **kwargs):
                self.calls.append(kwargs)
                return _Response(self.content)

        class _Client:
            def __init__(self, content):
                self.chat = SimpleNamespace(completions=_Completions(content))

        client = _Client(content)
        return client, client.chat.completions

    def test_returns_content_and_uses_non_streaming(self):
        client, completions = self._client("Kept OWNIT-1 and OWNIT-2 open.")
        summary = summarise_conversation(client, "m", [{"role": "user", "content": "touch OWNIT-1"}])
        assert summary == "Kept OWNIT-1 and OWNIT-2 open."
        assert completions.calls[0]["stream"] is False

    def test_keeps_identifiers_in_the_prompt(self):
        client, completions = self._client("done")
        summarise_conversation(client, "m", [{"role": "assistant", "content": "created OWNIT-12"}])
        prompt = completions.calls[0]["messages"][1]["content"]
        assert "OWNIT-12" in prompt

    def test_bounds_the_summary_to_max_chars(self):
        client, _ = self._client("z" * 5000)
        summary = summarise_conversation(client, "m", [{"role": "user", "content": "hi"}], max_chars=100)
        assert len(summary) <= 100

    def test_clipping_the_summary_never_cuts_mid_sentence(self):
        # Sentences joined; a 100-char cap must end at a sentence boundary, not
        # mid-word ("…sentence one. Two is a" -> "…sentence one.").
        text = "Sentence one is long enough to matter. Two is a second sentence that runs on and on. Three here."
        client, _ = self._client(text)
        summary = summarise_conversation(client, "m", [{"role": "user", "content": "hi"}], max_chars=70)
        assert len(summary) <= 70
        # Ends on a sentence terminator, never mid-word.
        assert summary.endswith(".") or summary.endswith("!") or summary.endswith("?")
        # The full sentence that ended is kept, and no half-word is left behind.
        assert "Two is a second" not in summary

    def test_merges_existing_summary(self):
        client, completions = self._client("combined")
        result = summarise_conversation(
            client, "m", [{"role": "user", "content": "new"}], existing_summary="old"
        )
        assert result == "combined"
        prompt = completions.calls[0]["messages"][1]["content"]
        assert "old" in prompt


@pytest.mark.unit
class TestMemoryBudget:
    def test_memory_budget_follows_the_model_context_size(self):
        small = SimpleNamespace(context_window=8_192, model="gpt-4")
        large = SimpleNamespace(context_window=1_000_000, model="gpt-4.1")
        assert memory_char_budget(small) < memory_char_budget(large)
        assert memory_char_budget(small) != memory_char_budget(large)

    def test_memory_budget_is_a_fraction_of_the_conversation_budget(self):
        provider = SimpleNamespace(context_window=128_000, model="gpt-4o")
        assert memory_char_budget(provider) < conversation_budget(provider) * 4
