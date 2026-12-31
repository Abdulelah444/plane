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
class TestOversizedPasteBecomesDocument:
    @pytest.mark.django_db
    def test_a_message_that_fits_is_sent_whole(self, create_user, workspace):
        provider = _provider(create_user, context_window=128_000)
        content = "x" * 12_000
        messages, documents = _convert_oversized_messages(
            create_user, workspace.slug, [{"role": "user", "content": content}], provider
        )
        assert documents == []
        assert messages[0]["content"] == content

    @pytest.mark.django_db
    def test_an_oversized_message_becomes_a_document(self, create_user, workspace):
        provider = _provider(create_user, context_window=1_000)
        content = "x" * 200_000
        messages, documents = _convert_oversized_messages(
            create_user, workspace.slug, [{"role": "user", "content": content}], provider
        )
        assert len(documents) == 1
        assert documents[0]["characters"] == len(content)
        # The message content is replaced with a note naming the document.
        assert "document_outline" in messages[0]["content"]
        assert str(documents[0]["id"]) in messages[0]["content"]
        # No attachment is created for a paste: it lives only in the store.
        assert FileAsset.objects.filter(
            user=create_user, entity_type=FileAsset.EntityTypeContext.COPILOT_ATTACHMENT
        ).count() == 0

    @pytest.mark.django_db
    def test_two_models_get_different_budgets(self, create_user, workspace):
        small = _provider(create_user, context_window=4_096, model="gpt-4", label="small")
        content = "x" * 20_000  # ~5,000 tokens: fits 200k, not 4k
        messages, documents = _convert_oversized_messages(
            create_user, workspace.slug, [{"role": "user", "content": content}], small
        )
        assert len(documents) == 1

        large = _provider(create_user, context_window=200_000, model="claude", label="large")
        messages, documents = _convert_oversized_messages(
            create_user, workspace.slug, [{"role": "user", "content": content}], large
        )
        assert documents == []
        assert messages[0]["content"] == content

    @pytest.mark.django_db
    def test_a_200000_character_paste_is_read_in_parts_to_its_last_line(self, create_user, workspace):
        """A 200,000-character paste becomes a document, read in parts to the end."""
        from plane.utils import copilot_documents

        last_line = "THE VERY LAST LINE OF THE PASTE"
        content = "x" * 200_000 + "\n" + last_line

        provider = _provider(create_user, context_window=1_000)
        messages, documents = _convert_oversized_messages(
            create_user, workspace.slug, [{"role": "user", "content": content}], provider
        )
        assert len(documents) == 1
        doc = copilot_documents.resolve_document(create_user, workspace.slug, documents[0]["id"])

        # The document is read in parts: page with the cursor until truncated is
        # false, and the last line is reachable on the final page.
        seen = []
        section_id = documents[0]["outline"][0]["id"]
        result = copilot_documents.read_section(doc.text, section_id)
        seen.append(result.get("text") or "")
        cursor = result.get("cursor")
        for _ in range(200):
            if not cursor:
                break
            result = copilot_documents.read_cursor(doc.text, cursor)
            assert "error" not in result, result
            seen.append(result.get("text") or "")
            cursor = result.get("cursor")

        full = "".join(seen)
        assert last_line in full


@pytest.mark.contract
class TestPastedTextIsNotDuplicatedAcrossTurns:
    """The long message stays in the transcript, so every later turn re-sends
    it: converting it again must reuse the existing document, not create a
    duplicate each turn."""

    @pytest.mark.django_db
    def test_the_same_pasted_text_reuses_its_document(self, create_user, workspace):
        from plane.db.models import CopilotDocument

        provider = _provider(create_user, context_window=1_000)
        content = "z" * 200_000
        messages = [{"role": "user", "content": content}]

        first_messages, first_documents = _convert_oversized_messages(create_user, workspace.slug, messages, provider)
        second_messages, second_documents = _convert_oversized_messages(create_user, workspace.slug, messages, provider)

        assert len(first_documents) == len(second_documents) == 1
        assert first_documents[0]["id"] == second_documents[0]["id"]
        assert first_messages[0]["content"] == second_messages[0]["content"]
        assert CopilotDocument.objects.filter(session__workspace=workspace).count() == 1

    @pytest.mark.django_db
    def test_a_different_text_of_the_same_size_is_a_new_document(self, create_user, workspace):
        from plane.db.models import CopilotDocument

        provider = _provider(create_user, context_window=1_000)
        _, first_docs = _convert_oversized_messages(
            create_user, workspace.slug, [{"role": "user", "content": "a" * 200_000}], provider
        )
        _, second_docs = _convert_oversized_messages(
            create_user, workspace.slug, [{"role": "user", "content": "b" * 200_000}], provider
        )
        assert first_docs[0]["id"] != second_docs[0]["id"]
        assert CopilotDocument.objects.filter(session__workspace=workspace).count() == 2
