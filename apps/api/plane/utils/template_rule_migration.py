# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Translate the known English coverage sentences into structured rules.

Templates were shipped with prose like

    "each requests.refused_when item is covered by a tests row of kind refused for that request"

which nothing ever ran. This maps the sentences actually in use to real rules, so
existing templates gain working flags without being re-imported. A sentence we do
not recognise is kept verbatim as an ``unchecked`` rule: it shows up as
"not checked" with its text, instead of looking enforced.
"""

from __future__ import annotations

import re
import uuid

_COVERED = re.compile(
    r"each\s+(?P<from>\w+)\.(?P<field>\w+)\s+item\s+is\s+covered\s+by\s+a\s+"
    r"(?P<to>\w+)\s+row\s+of\s+kind\s+(?P<kind_value>\w+)(?:\s+for\s+that\s+(?P<link>\w+))?",
    re.IGNORECASE,
)

_AT_LEAST_ONE = re.compile(
    r"each\s+(?P<from>\w+)\s+has\s+a\s+(?P<to>\w+)\s+row\s+of\s+kind\s+(?P<kind_value>\w+)",
    re.IGNORECASE,
)

_EXACTLY_ONCE = re.compile(
    r"each\s+(?P<from>\w+)\.(?P<field>\w+)\s+appears\s+in\s+exactly\s+one\s+"
    r"(?P<to>\w+)\.(?P<target_field>\w+)",
    re.IGNORECASE,
)


def _normalise_section(name: str, known: list[str] | None = None) -> str:
    """Map a sentence's singular noun onto a section key ("request" -> "requests").

    The sentences are English ("each request has …"), while keys are slugs
    ("requests"). When the caller knows the template's keys, prefer the one that
    matches; otherwise fall back to the obvious plural.
    """
    word = (name or "").strip().lower()
    if known:
        for key in known:
            if key.lower() in (word, f"{word}s", f"{word}es"):
                return key
            if f"{key.lower()}s" == word:
                return key
    if word.endswith("s"):
        return word
    return f"{word}s"


def sentence_to_rule(sentence: str, known_sections: list[str] | None = None) -> dict:
    """One prose sentence as a structured rule (or an unchecked one)."""
    text = " ".join((sentence or "").split())
    rule_id = f"r-{uuid.uuid4().hex[:8]}"

    match = _EXACTLY_ONCE.match(text)
    if match:
        return {
            "id": rule_id,
            "kind": "appears_exactly_once",
            "from": _normalise_section(match.group("from"), known_sections),
            "field": match.group("field"),
            "to": _normalise_section(match.group("to"), known_sections),
            "target_field": match.group("target_field"),
            "label": text,
        }

    match = _COVERED.match(text)
    if match:
        return {
            "id": rule_id,
            "kind": "covered_by",
            "from": _normalise_section(match.group("from"), known_sections),
            "field": match.group("field"),
            "to": _normalise_section(match.group("to"), known_sections),
            # A tests table carries "succeeds or refused" in a column called kind.
            "kind_field": "kind",
            "kind_value": match.group("kind_value"),
            "link_field": match.group("link") or match.group("field"),
            "case_label": "refusal case",
            "label": text,
        }

    match = _AT_LEAST_ONE.match(text)
    if match:
        # "each request has a tests row of kind succeeds": every id in the source
        # must appear in at least one target row of that kind.
        return {
            "id": rule_id,
            "kind": "has_at_least_one",
            "from": _normalise_section(match.group("from"), known_sections),
            "field": "id",
            "to": match.group("to"),
            "target_field": "request",
            "kind_field": "kind",
            "kind_value": match.group("kind_value"),
            "label": text,
        }

    # Unrecognised: keep the words so a person can see what was not run.
    return {
        "id": rule_id,
        "kind": "unknown",
        "label": text or "(empty rule)",
    }
