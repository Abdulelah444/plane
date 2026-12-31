# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The document store's pure functions: outline, read, find, quote.

No database here — the exact-wording guarantees are about the text, so they are
tested on strings alone. The word-for-word hash test is the headline: ten
sections, each holding a block to copy verbatim, round-trip through
``document_outline`` + ``document_read``/``document_quote`` with every character
intact.
"""

import hashlib

import pytest

from plane.utils.copilot_documents import (
    document_outline,
    document_sections,
    find_in_document,
    quote_section,
    read_section,
)


def _instruction(sections: int = 10, tail: str = "THE SENTENCE THAT APPEARS ONLY ONCE AT THE END.") -> str:
    """A long instruction doc: numbered headings, one block per section, a tail.

    Each section holds a block marked for word-for-word copying; the document
    ends with a sentence that appears nowhere else, to test ``find``.
    """
    parts = []
    for index in range(1, sections + 1):
        parts.append(f"## Section {index}: Requests\n\nIntro for {index}.\n\nPASTE AS IS {index}:: unique-block-{index}\n")
    return "\n".join(parts) + "\n\n" + tail


@pytest.mark.unit
class TestDocumentSections:
    def test_headings_become_h_sections(self):
        sections = document_sections("## A\nright\n\n### B\nnested\n\n## C\n")
        assert [s["id"] for s in sections] == ["h1", "h2", "h3"]
        assert sections[0]["name"] == "A"

    def test_no_headings_become_blank_line_blocks(self):
        text = "First block, labelled by this first line.\nmore\n\nSecond block here.\nmore still"
        sections = document_sections(text)
        assert [s["id"] for s in sections] == ["s1", "s2"]
        assert sections[0]["name"].startswith("First block")

    def test_outline_of_heading_document_lists_sizes(self):
        outline = document_outline("## A\nhello\n\n## B\nshort")
        assert [item["id"] for item in outline] == ["h1", "h2"]
        assert all(isinstance(item["size"], int) and item["size"] >= 0 for item in outline)


@pytest.mark.unit
class TestReadAndQuote:
    def test_read_returns_exact_section_text(self):
        text = "## A\nbody one\n\n## B\nbody two"
        assert read_section(text, "h2")["text"] == "## B\nbody two"

    def test_read_by_unique_name(self):
        text = "## One\nx\n\n## Two\ny"
        assert read_section(text, "Two")["text"] == "## Two\ny"

    def test_quote_is_verbatim(self):
        text = "## Blob\nline one  \n  two spaces   here"
        result = quote_section(text, "h1")
        assert result["verbatim"] is True
        assert result["text"].endswith("line one  \n  two spaces   here")


@pytest.mark.unit
class TestWordForWordHash:
    def test_all_ten_blocks_survive_character_for_character(self):
        text = _instruction()
        outline = document_outline(text)
        assert len(outline) == 10

        recovered = []
        for item in outline:
            section = quote_section(text, item["id"])["text"]
            for line in section.splitlines():
                if "PASTE AS IS" in line:
                    recovered.append(line.strip())

        expected = [f"PASTE AS IS {i}:: unique-block-{i}" for i in range(1, 11)]
        assert recovered == expected

        # The literal hash the report asks for: recovered vs. expected.
        recovered_hash = hashlib.sha256("".join(recovered).encode("utf-8")).hexdigest()
        expected_hash = hashlib.sha256("".join(expected).encode("utf-8")).hexdigest()
        assert recovered_hash == expected_hash


@pytest.mark.unit
class TestFind:
    def test_find_locates_a_sentence_that_appears_once_near_the_end(self):
        text = _instruction()
        matches = find_in_document(text, "THE SENTENCE THAT APPEARS ONLY ONCE AT THE END.")["matches"]
        assert len(matches) == 1
        assert matches[0]["section"] == "h10"
        assert "ONLY ONCE" in matches[0]["excerpt"]

    def test_find_labels_matches_with_their_section(self):
        text = "## A\nalpha\n\n## B\nbeta\n\n## C\nalpha again"
        matches = find_in_document(text, "alpha")["matches"]
        assert {m["section"] for m in matches} == {"h1", "h3"}

    def test_find_falls_back_to_meaning(self):
        text = "## A\nthe quick brown fox\n\n## B\nnothing here"
        result = find_in_document(text, "quick fox")
        assert result["matches"], "a token-overlap match should be found"
        assert result["matches"][0]["section"] == "h1"