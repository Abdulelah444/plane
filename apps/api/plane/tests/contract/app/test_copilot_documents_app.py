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
    def test_an_oversized_message_becomes_a_document_and_an_attachment(self, create_user, workspace):
        provider = _provider(create_user, context_window=1_000)
        content = "## Section 1\nblock one\n\n## Section 2\nblock two\n" + ("x" * 40_000)
        messages, pasted = _convert_oversized_messages(
            create_user, workspace.slug, [{"role": "user", "content": content}], provider
        )
        assert len(pasted) == 1
        documents = session_documents(create_user, workspace.slug)
        assert len(documents) == 1
        assert documents[0]["name"] == "Pasted text"
        assert documents[0]["characters"] == len(content)
        # The document's outline lists every heading, so the model can navigate.
        assert any(item["id"] == "h1" for item in documents[0]["outline"])

    @pytest.mark.django_db
    def test_a_message_that_fits_is_sent_whole_and_registers_no_document(self, create_user, workspace):
        provider = _provider(create_user, context_window=128_000)
        content = "Short message, no document needed."
        messages, pasted = _convert_oversized_messages(
            create_user, workspace.slug, [{"role": "user", "content": content}], provider
        )
        assert pasted == []
        assert messages[0]["content"] == content
        assert session_documents(create_user, workspace.slug) == []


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