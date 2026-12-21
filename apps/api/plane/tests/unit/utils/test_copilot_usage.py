# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Daily copilot token budgets and the usage they are checked against.

Proves the acceptance criteria: a daily budget that is spent returns a clear
error, and token usage is actually stored — both at the aggregate level and
end-to-end through the background turn worker using a stub that reports usage.
"""

from types import SimpleNamespace

import pytest

from plane.bgtasks.copilot_turn_task import _run_turn
from plane.db.models import CopilotMessage, CopilotTurn, CopilotUsage
from plane.utils import ai_copilot
from plane.utils.copilot_usage import (
    USER_TOKEN_BUDGET_KEY,
    WORKSPACE_TOKEN_BUDGET_KEY,
    CopilotBudgetError,
    check_token_budget,
    record_copilot_usage,
    usage_today,
)


class FakeRedis:
    def __init__(self):
        self._streams = {}

    def xadd(self, key, fields):
        self._streams.setdefault(key, []).append(dict(fields))
        return "0-0"

    def expire(self, key, ttl):
        return True

    def set(self, key, value, ex=None):
        return True

    def get(self, key):
        return None


class _Delta:
    def __init__(self, content=None, tool_calls=None):
        self.content = content
        self.tool_calls = tool_calls


class _Choice:
    def __init__(self, delta):
        self.delta = delta


class _Chunk:
    def __init__(self, choices):
        self.choices = choices


class _UsageChunk:
    """The final chunk of an ``include_usage`` stream: no choices, usage set."""

    def __init__(self, prompt, completion, cached):
        self.choices = []
        self.usage = SimpleNamespace(
            prompt_tokens=prompt,
            completion_tokens=completion,
            prompt_tokens_details=SimpleNamespace(cached_tokens=cached),
        )


class _Stream:
    def __init__(self, chunks):
        self._chunks = chunks

    def __iter__(self):
        return iter(self._chunks)


class _Completions:
    def __init__(self, rounds):
        self._rounds = rounds
        self.calls = 0

    def create(self, **kwargs):
        chunks = self._rounds[self.calls]
        self.calls += 1
        return _Stream(chunks)


class _Client:
    def __init__(self, rounds):
        self.chat = SimpleNamespace(completions=_Completions(rounds))


def _provider():
    return SimpleNamespace(api_key="k", base_url="https://x/v1", model="m", label="x", source="user")


def _make_turn(workspace, create_user):
    return CopilotTurn.objects.create(
        workspace=workspace,
        user=create_user,
        kind=CopilotTurn.KIND_PROPOSE,
        payload={"messages": [{"role": "user", "content": "hi"}]},
    )


@pytest.mark.django_db
class TestBudget:
    def test_budget_exceeded_returns_clear_error(self, workspace, create_user):
        """Spending the budget makes the next check raise with a clear message."""
        workspace.ai_settings = {WORKSPACE_TOKEN_BUDGET_KEY: 100}
        workspace.save()
        # Pretend 120 tokens were already spent today.
        record_copilot_usage(
            workspace,
            create_user,
            {"prompt_tokens": 80, "completion_tokens": 40, "cached_tokens": 0},
        )

        with pytest.raises(CopilotBudgetError) as exc:
            check_token_budget(workspace, create_user)
        assert "budget" in exc.value.message
        assert "120" in exc.value.message
        assert exc.value.code == "token_budget_exceeded"

    def test_user_budget_is_independent_of_workspace(self, workspace, create_user):
        """A member's own budget trips before the workspace's larger one."""
        workspace.ai_settings = {WORKSPACE_TOKEN_BUDGET_KEY: 1_000_000, USER_TOKEN_BUDGET_KEY: 10}
        workspace.save()
        record_copilot_usage(workspace, create_user, {"prompt_tokens": 6, "completion_tokens": 4})

        with pytest.raises(CopilotBudgetError) as exc:
            check_token_budget(workspace, create_user)
        assert "your account" in exc.value.message

    def test_unlimited_when_blank(self, workspace, create_user):
        """No budget configured means no error, however much is spent."""
        workspace.ai_settings = {}
        workspace.save()
        record_copilot_usage(workspace, create_user, {"prompt_tokens": 9999, "completion_tokens": 9999})
        check_token_budget(workspace, create_user)  # does not raise

    def test_record_usage_aggregates_today(self, workspace, create_user):
        """Two turns sum into the one row for the (workspace, user, date)."""
        record_copilot_usage(workspace, create_user, {"prompt_tokens": 5, "completion_tokens": 3, "cached_tokens": 2})
        record_copilot_usage(workspace, create_user, {"prompt_tokens": 7, "completion_tokens": 4, "cached_tokens": 1})

        row = CopilotUsage.objects.get(workspace=workspace, user=create_user)
        assert row.prompt_tokens == 12
        assert row.completion_tokens == 7
        assert row.cached_tokens == 3
        assert row.calls == 2
        assert usage_today(workspace, create_user)["user"]["prompt_tokens"] == 12


@pytest.mark.django_db
class TestUsageStoredFromStub:
    def test_usage_is_stored_on_message_and_aggregate(self, workspace, create_user, monkeypatch):
        """A stub stream that reports usage stores it on the message and the row."""
        round_chunks = [
            _Chunk([_Choice(_Delta(content="Hello."))]),
            _UsageChunk(prompt=21, completion=8, cached=5),
        ]
        monkeypatch.setattr(ai_copilot, "OpenAI", lambda **kw: _Client([round_chunks]))

        turn = _make_turn(workspace, create_user)
        _run_turn(str(turn.id), redis=FakeRedis(), provider=_provider(), manage_connections=False)

        turn.refresh_from_db()
        assert turn.status == CopilotTurn.STATUS_DONE
        assert turn.prompt_tokens == 21
        assert turn.completion_tokens == 8
        assert turn.cached_tokens == 5

        message = CopilotMessage.objects.get(session=turn.session, role=CopilotMessage.ROLE_ASSISTANT)
        assert message.content == "Hello."
        assert message.prompt_tokens == 21
        assert message.completion_tokens == 8
        assert message.cached_tokens == 5

        aggregate = CopilotUsage.objects.get(workspace=workspace, user=create_user)
        assert aggregate.prompt_tokens == 21
        assert aggregate.completion_tokens == 8
        assert aggregate.calls == 1

    def test_worker_refuses_when_budget_spent(self, workspace, create_user, monkeypatch):
        """The worker re-checks the budget and fails the turn with the clear error."""
        workspace.ai_settings = {WORKSPACE_TOKEN_BUDGET_KEY: 50}
        workspace.save()
        record_copilot_usage(workspace, create_user, {"prompt_tokens": 40, "completion_tokens": 20})

        turn = _make_turn(workspace, create_user)
        redis = FakeRedis()
        _run_turn(str(turn.id), redis=redis, provider=_provider(), manage_connections=False)

        turn.refresh_from_db()
        assert turn.status == CopilotTurn.STATUS_ERROR
        assert "budget" in turn.error
