# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The tool-result cap is derived from the model, through the real provider path.

A saved ``UserAIProvider`` with no explicit ``max_result_chars`` resolves to a
cap that follows its context window; an explicit value still wins; the instance
provider derives its cap too. Earlier the cap was a flat 12000 for every model,
because the provider always carried an explicit default.
"""

import pytest

from plane.db.models import UserAIProvider
from plane.license.utils.encryption import encrypt_data
from plane.utils.ai_provider import ResolvedAIProvider, resolve_provider
from plane.utils.copilot_text import current_result_cap


def _save_provider(user, *, context_window, model="gpt-4o", max_result_chars=None, label="stub"):
    return UserAIProvider.objects.create(
        user=user,
        label=label,
        kind=UserAIProvider.KIND_OPENAI_COMPATIBLE,
        base_url="https://api.openai.com/v1",
        model=model,
        api_key_encrypted=encrypt_data("sk-test"),
        is_default=True,
        context_window=context_window,
        max_result_chars=max_result_chars,
    )


@pytest.mark.contract
class TestResultCapFollowsTheModel:
    @pytest.mark.django_db
    def test_two_models_get_different_caps_through_resolve_provider(self, create_user):
        small = _save_provider(create_user, context_window=8_192, model="gpt-4", label="small")
        resolved = resolve_provider(create_user, "chat")
        assert resolved.model == "gpt-4"
        small_cap = current_result_cap(resolved)

        # Swap the default provider for a large-window model.
        small.is_default = False
        small.save(update_fields=["is_default"])
        _save_provider(create_user, context_window=1_000_000, model="gpt-4.1", label="large")
        resolved = resolve_provider(create_user, "chat")
        large_cap = current_result_cap(resolved)

        assert small_cap < large_cap, (small_cap, large_cap)
        assert small_cap != 12_000 or large_cap != 12_000
        assert (small_cap, large_cap) == (4096, 500_000)

    @pytest.mark.django_db
    def test_an_explicit_cap_wins(self, create_user):
        _save_provider(create_user, context_window=1_000_000, model="gpt-4.1", max_result_chars=7_654)
        resolved = resolve_provider(create_user, "chat")
        assert resolved.max_result_chars == 7_654
        assert current_result_cap(resolved) == 7_654

    @pytest.mark.django_db
    def test_a_row_still_holding_the_old_default_is_treated_as_unset(self, create_user):
        # A saved row holding 12000 (the old column default) cannot be told
        # apart from someone choosing 12000, so it means "unset".
        _save_provider(create_user, context_window=8_192, model="gpt-4", max_result_chars=12_000)
        resolved = resolve_provider(create_user, "chat")
        assert resolved.max_result_chars is None
        assert current_result_cap(resolved) == 4096

    @pytest.mark.django_db
    def test_the_instance_provider_derives_its_cap_too(self, create_user, monkeypatch):
        from plane.app.views.external import base as external_base

        # No personal provider: resolution falls to the instance provider.
        monkeypatch.setattr(external_base, "get_llm_config", lambda: ("sk-instance", "gpt-4.1", "openai"))
        monkeypatch.setattr(external_base, "SUPPORTED_BASE_URLS", {}, raising=False)

        resolved = resolve_provider(create_user, "chat")
        assert resolved.source == "instance"
        assert resolved.max_result_chars is None
        assert current_result_cap(resolved) == 500_000

    def test_a_resolved_provider_without_an_explicit_cap_carries_none(self):
        provider = ResolvedAIProvider(
            base_url="https://api.openai.com/v1",
            model="gpt-4o",
            api_key="k",
            label="x",
            source="user",
            context_window=128_000,
        )
        assert provider.max_result_chars is None
        assert current_result_cap(provider) == 64_000
