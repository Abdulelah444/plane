# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""No cutoffs: an oversized paste becomes a chat attachment, never a silent cut.

A user message that fits the model's input budget is sent whole; one that does
not is stored as a ``FileAsset`` (``COPILOT_ATTACHMENT``) and its content is
replaced with a one-line note naming the attachment, so the model reads the full
text through ``read_attachment``. Two providers with different context windows
get different budgets.
"""

import pytest

from plane.app.views.ai_copilot import _convert_oversized_messages
from plane.db.models import FileAsset, UserAIProvider
from plane.utils.ai_provider import ResolvedAIProvider


def _provider(user, *, context_window, model="gpt-4o", label="stub"):
    from plane.license.utils.encryption import encrypt_data

    UserAIProvider.objects.create(
        user=user,
        label=label,
        kind=UserAIProvider.KIND_OPENAI_COMPATIBLE,
        base_url="https://api.openai.com/v1",
        model=model,
        api_key_encrypted=encrypt_data("sk-test"),
        is_default=True,
    )
    return ResolvedAIProvider(
        base_url="https://api.openai.com/v1",
        model=model,
        api_key="sk-test",
        label=label,
        source="user",
        context_window=context_window,
    )


@pytest.mark.contract
class TestOversizedPasteBecomesAttachment:
    @pytest.mark.django_db
    def test_a_message_that_fits_is_sent_whole(self, create_user, workspace):
        provider = _provider(create_user, context_window=128_000)
        content = "x" * 12_000
        messages, pasted = _convert_oversized_messages(
            create_user, workspace.slug, [{"role": "user", "content": content}], provider
        )
        assert pasted == []
        assert messages[0]["content"] == content

    @pytest.mark.django_db
    def test_an_oversized_message_becomes_an_attachment(self, create_user, workspace):
        provider = _provider(create_user, context_window=1_000)
        content = "x" * 200_000
        messages, pasted = _convert_oversized_messages(
            create_user, workspace.slug, [{"role": "user", "content": content}], provider
        )
        assert len(pasted) == 1
        assert pasted[0]["characters"] == len(content)
        # The message content is replaced with a note naming the attachment.
        assert "read_attachment" in messages[0]["content"]
        assert str(pasted[0]["id"]) in messages[0]["content"]
        # The attachment is a real FileAsset the model can read.
        asset = FileAsset.objects.get(pk=pasted[0]["id"])
        assert asset.entity_type == FileAsset.EntityTypeContext.COPILOT_ATTACHMENT

    @pytest.mark.django_db
    def test_two_models_get_different_budgets(self, create_user, workspace):
        small = _provider(create_user, context_window=4_096, model="gpt-4", label="small")
        content = "x" * 20_000  # ~5,000 tokens: fits 200k, not 4k
        messages, pasted = _convert_oversized_messages(
            create_user, workspace.slug, [{"role": "user", "content": content}], small
        )
        assert len(pasted) == 1

        large = _provider(create_user, context_window=200_000, model="claude", label="large")
        messages, pasted = _convert_oversized_messages(
            create_user, workspace.slug, [{"role": "user", "content": content}], large
        )
        assert pasted == []
        assert messages[0]["content"] == content

    @pytest.mark.django_db
    def test_a_200000_character_paste_is_read_in_parts_to_its_last_line(self, create_user, workspace):
        """A 200,000-character paste becomes an attachment, read in parts to the end."""
        from plane.utils.copilot_attachment import read_attachment

        last_line = "THE VERY LAST LINE OF THE PASTE"
        content = "x" * 200_000 + "\n" + last_line

        provider = _provider(create_user, context_window=1_000)
        messages, pasted = _convert_oversized_messages(
            create_user, workspace.slug, [{"role": "user", "content": content}], provider
        )
        assert len(pasted) == 1
        attachment_id = pasted[0]["id"]

        # The attachment is read in parts: page with the cursor until truncated
        # is false, and the last line is reachable on the final page.
        seen = []
        cursor = None
        for _ in range(200):
            page = read_attachment(create_user, workspace.slug, attachment_id, cursor=cursor)
            assert "error" not in page, page
            seen.append(page.get("text") or "")
            if not page.get("truncated"):
                break
            cursor = page.get("cursor")
        else:
            raise AssertionError("the attachment never finished paging")

        full = "".join(seen)
        assert last_line in full


@pytest.mark.contract
class TestPastedTextIsNotDuplicatedAcrossTurns:
    """The long message stays in the transcript, so every later turn re-sends
    it: converting it again must reuse the existing attachment, not create a
    duplicate each turn."""

    @pytest.mark.django_db
    def test_the_same_pasted_text_reuses_its_attachment(self, create_user, workspace):
        from plane.db.models import FileAsset

        provider = _provider(create_user, context_window=1_000)
        content = "z" * 200_000
        messages = [{"role": "user", "content": content}]

        first_messages, first_pasted = _convert_oversized_messages(create_user, workspace.slug, messages, provider)
        second_messages, second_pasted = _convert_oversized_messages(create_user, workspace.slug, messages, provider)

        assert len(first_pasted) == len(second_pasted) == 1
        assert first_pasted[0]["id"] == second_pasted[0]["id"]
        assert first_messages[0]["content"] == second_messages[0]["content"]
        assert FileAsset.objects.filter(workspace=workspace, attributes__pasted_text=True).count() == 1

    @pytest.mark.django_db
    def test_a_legacy_row_without_hash_is_only_reused_when_its_content_matches(
        self, create_user, workspace, monkeypatch
    ):
        from plane.db.models import FileAsset
        from plane.utils import copilot_attachment

        # A legacy pasted row: no stored hash, content "a" * 200,000.
        legacy = FileAsset.objects.create(
            attributes={"name": "Pasted text", "type": "text/plain", "size": 200_000, "pasted_text": True},
            asset="legacy-pasted-text",
            size=200_000,
            user=create_user,
            created_by=create_user,
            updated_by=create_user,
            entity_type=FileAsset.EntityTypeContext.COPILOT_ATTACHMENT,
            workspace=workspace,
            is_uploaded=True,
        )
        monkeypatch.setattr(copilot_attachment, "read_bytes", lambda asset: b"a" * 200_000)

        provider = _provider(create_user, context_window=1_000)
        # A DIFFERENT text of the same byte size.
        content = "b" * 200_000
        messages, pasted = _convert_oversized_messages(
            create_user, workspace.slug, [{"role": "user", "content": content}], provider
        )

        assert len(pasted) == 1
        assert pasted[0]["id"] != str(legacy.id)
        asset = FileAsset.objects.get(pk=pasted[0]["id"])
        assert asset.attributes.get("pasted_text") is True
        assert asset.attributes.get("pasted_hash") != legacy.attributes.get("pasted_hash")
