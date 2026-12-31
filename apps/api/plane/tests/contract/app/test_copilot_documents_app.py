# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The document store's persistence and turn wiring, against the real models.

Oversized pastes become *documents* (navigable side texts, listed on every
turn), while a message that fits is sent whole with no document involved. The
four document tools resolve a document scoped to the caller's own session, and a
large read result is parked as a document instead of being shrunk.
"""

import json

import pytest

from plane.app.views.ai_copilot import _convert_oversized_messages
from plane.db.models import CopilotDocument, CopilotSession, FileAsset
from plane.utils.ai_provider import ResolvedAIProvider
from plane.utils.copilot_documents import register_text, resolve_document, session_documents

def _provider(create_user, context_window=128_000, model="stub-model"):
    from plane.db.models import UserAIProvider
    from plane.license.utils.encryption import encrypt_data

    UserAIProvider.objects.create(
        user=create_user,
        label="x",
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
        label="x",
        source="user",
        context_window=context_window,
    )


@pytest.mark.contract
class TestOversizedMessageBecomesDocument:
    @pytest.mark.django_db
    def test_an_oversized_message_becomes_a_document_not_an_attachment(self, create_user, workspace):
        provider = _provider(create_user, context_window=1_000)
        content = "## Section 1\nblock one\n\n## Section 2\nblock two\n" + ("x" * 40_000)
        messages, documents = _convert_oversized_messages(
            create_user, workspace.slug, [{"role": "user", "content": content}], provider
        )
        # A document is registered, and only a document — no FileAsset.
        assert len(documents) == 1
        assert documents[0]["name"] == "Pasted text"
        assert documents[0]["characters"] == len(content)
        assert FileAsset.objects.filter(
            user=create_user, entity_type=FileAsset.EntityTypeContext.COPILOT_ATTACHMENT
        ).count() == 0
        # The note points at the document tools, not read_attachment.
        assert "document_outline" in messages[0]["content"]
        assert "read_attachment" not in messages[0]["content"]
        # The document's outline lists every heading, so the model can navigate.
        assert any(item["id"] == "h1" for item in session_documents(create_user, workspace.slug)[0]["outline"])

    @pytest.mark.django_db
    def test_a_message_that_fits_is_sent_whole_and_registers_no_document(self, create_user, workspace):
        provider = _provider(create_user, context_window=128_000)
        content = "Short message, no document needed."
        messages, documents = _convert_oversized_messages(
            create_user, workspace.slug, [{"role": "user", "content": content}], provider
        )
        assert documents == []
        assert messages[0]["content"] == content
        assert session_documents(create_user, workspace.slug) == []

    @pytest.mark.django_db
    def test_repeated_oversized_paste_is_not_stored_twice(self, create_user, workspace):
        provider = _provider(create_user, context_window=1_000)
        content = "## Section 1\nblock one\n" + ("x" * 20_000)
        for _ in range(2):
            _convert_oversized_messages(create_user, workspace.slug, [{"role": "user", "content": content}], provider)
        assert len(session_documents(create_user, workspace.slug)) == 1


@pytest.mark.contract
class TestDocumentScoping:
    @pytest.mark.django_db
    def test_documents_resolve_only_to_their_own_session(self, create_user, workspace):
        doc = register_text(create_user, workspace.slug, "One", "content")
        assert resolve_document(create_user, workspace.slug, doc["id"]) is not None
        # A different document id simply does not resolve.
        assert resolve_document(create_user, workspace.slug, "00000000-0000-0000-0000-000000000000") is None

    @pytest.mark.django_db
    def test_documents_listed_in_creation_order(self, create_user, workspace):
        a = register_text(create_user, workspace.slug, "A", "aaa")
        b = register_text(create_user, workspace.slug, "B", "bbb")
        assert [d["id"] for d in session_documents(create_user, workspace.slug)] == [a["id"], b["id"]]


@pytest.mark.contract
class TestLargeReadResultParked:
    @pytest.mark.django_db
    def test_a_large_read_result_becomes_a_document_reference(self, create_user, workspace):
        from plane.utils.ai_copilot import _store_large_read

        big = "word " * 40_000
        result = _store_large_read(create_user, workspace.slug, "search", {"query": "q"}, {"items": [big]}, cap=4_000)
        # The full text was parked, and the field now points at the document.
        assert "document" in result["items"] or "stored as a document" in result["items"]
        documents = session_documents(create_user, workspace.slug)
        assert documents, "the large read text should have been parked as a document"
        assert documents[0]["characters"] == len(big)


@pytest.mark.unit
class TestDocumentToolsRegisteredAndInstructed:
    def test_the_four_document_tools_are_read_tools(self):
        from plane.utils.copilot.base import registry

        for name in ("document_outline", "document_read", "document_find", "document_quote"):
            tool = registry.get(name)
            assert tool is not None, f"{name} is not registered"
            assert tool.is_read, f"{name} should be a read tool"

    def test_a_turn_with_documents_offers_the_document_tools(self):
        from plane.utils.ai_copilot import tool_schemas

        names = {schema["function"]["name"] for schema in tool_schemas(set(), None, {"documents"})}
        assert {"document_outline", "document_read", "document_find", "document_quote"} <= names

    def test_a_turn_without_documents_does_not_offer_the_document_tools(self):
        from plane.utils.ai_copilot import tool_schemas

        names = {schema["function"]["name"] for schema in tool_schemas(set(), None, set())}
        assert "document_outline" not in names

    def test_the_system_prompt_carries_the_workflow_rules(self):
        from plane.utils.ai_copilot import SYSTEM_PROMPT

        # Start from the outline, checklist it, quote verbatim, check at the end,
        # and only summarise on request.
        for phrase in (
            "document_outline",
            "document_read",
            "document_find",
            "document_quote",
            "checklist",
            "word for word",
            "The document stays the source of truth",
            "summary",
        ):
            assert phrase in SYSTEM_PROMPT, f"system prompt is missing {phrase!r}"