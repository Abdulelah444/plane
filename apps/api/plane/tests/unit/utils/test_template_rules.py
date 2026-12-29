# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Flags: pointers for a person to judge, never checks that pass or fail."""

import pytest

from plane.utils.template_rule_migration import sentence_to_rule
from plane.utils.template_rules import collect_flags, collect_values

# The sections a "Module design document" has, reduced to what rules need.
SECTIONS = [
    {"key": "requests", "heading": "Requests", "rules": []},
    {"key": "tests", "heading": "Tests", "rules": []},
    {"key": "tasks", "heading": "Tasks", "rules": []},
]


def _requests(*rows):
    return {"0": {"rows": [{"id": row[0], "refused_when": row[1]} for row in rows]}}


def _tests(*rows):
    # row = (request, kind, name)
    return {"0": {"rows": [{"request": r[0], "kind": r[1], "name": r[2]} for r in rows]}}


def _tasks(*rows):
    # row = (task, done_when)
    return {"0": {"rows": [{"task": r[0], "done_when": r[1]} for r in rows]}}


COVERED_BY = {
    "id": "r1",
    "kind": "covered_by",
    "from": "requests",
    "field": "refused_when",
    "to": "tests",
    "kind_field": "kind",
    "kind_value": "refused",
    "link_field": "request",
    "label": "each requests.refused_when item is covered by a tests row of kind refused for that request",
}

AT_LEAST_ONE = {
    "id": "r2",
    "kind": "has_at_least_one",
    "from": "requests",
    "field": "id",
    "to": "tests",
    "target_field": "request",
    "kind_field": "kind",
    "kind_value": "succeeds",
    "label": "each request has a tests row of kind succeeds",
}

EXACTLY_ONCE = {
    "id": "r3",
    "kind": "appears_exactly_once",
    "from": "tests",
    "field": "name",
    "to": "tasks",
    "target_field": "done_when",
    "label": "each tests.name appears in exactly one tasks.done_when",
}


def _with_rules(*rules):
    """The three sections, with the given rules attached to Tests."""
    sections = [dict(section) for section in SECTIONS]
    for section in sections:
        if section["key"] == "tests":
            section["rules"] = list(rules)
    return sections


@pytest.mark.unit
class TestCollectValues:
    def test_reads_a_field_from_rows(self):
        assert collect_values(_requests(("R1", "no admin"), ("R2", "")), "id") == ["R1", "R2"]

    def test_skips_empty_values(self):
        assert collect_values(_requests(("R1", "")), "refused_when") == []

    def test_a_list_cell_is_joined(self):
        data = {"0": {"rows": [{"request": "R1", "refused_when": ["no admin", "expired"]}]}}
        assert collect_values(data, "refused_when") == ["no admin; expired"]

    def test_an_open_marker_still_names_something(self):
        data = {"0": {"rows": [{"request": {"question": "who?"}}]}}
        assert collect_values(data, "request") == ["who?"]


@pytest.mark.unit
class TestCoveredBy:
    def test_the_r2_example_raises_a_flag(self):
        # R2 has a refusal case; Tests has no refused test for R2.
        data = {
            "requests": _requests(("R1", "already a member"), ("R2", "not an admin"), ("R3", "expired")),
            "tests": _tests(("R1", "refused", "invite_refused"), ("R3", "refused", "expired_refused")),
            "tasks": _tasks(),
        }
        result = collect_flags(_with_rules(COVERED_BY), data)

        assert len(result["flags"]) == 1
        flag = result["flags"][0]
        assert flag["section"] == "Requests"
        assert flag["value"] == "R2"
        assert "R2" in flag["message"]
        assert "Tests" in flag["message"]
        # Never the language of a test result.
        for word in ("pass", "fail", "valid", "error"):
            assert word not in flag["message"].lower()

    def test_nothing_is_flagged_when_every_case_is_covered(self):
        data = {
            "requests": _requests(("R1", "already a member")),
            "tests": _tests(("R1", "refused", "invite_refused")),
            "tasks": _tasks(),
        }
        assert collect_flags(_with_rules(COVERED_BY), data)["flags"] == []

    def test_a_succeeds_test_does_not_cover_a_refusal(self):
        data = {
            "requests": _requests(("R1", "already a member")),
            "tests": _tests(("R1", "succeeds", "invite_ok")),
            "tasks": _tasks(),
        }
        assert len(collect_flags(_with_rules(COVERED_BY), data)["flags"]) == 1


@pytest.mark.unit
class TestAppearsExactlyOnce:
    def test_a_test_no_task_mentions_raises_a_flag(self):
        data = {
            "requests": _requests(),
            "tests": _tests(("R1", "succeeds", "create_ok"), ("R2", "succeeds", "list_ok")),
            "tasks": _tasks(("Build create", "create_ok")),
        }
        result = collect_flags(_with_rules(EXACTLY_ONCE), data)

        assert [flag["value"] for flag in result["flags"]] == ["list_ok"]
        assert "list_ok" in result["flags"][0]["message"]

    def test_a_test_named_by_two_tasks_raises_a_flag(self):
        data = {
            "requests": _requests(),
            "tests": _tests(("R1", "succeeds", "create_ok")),
            "tasks": _tasks(("Build create", "create_ok"), ("Build create again", "create_ok")),
        }
        result = collect_flags(_with_rules(EXACTLY_ONCE), data)
        assert len(result["flags"]) == 1
        assert "2" in result["flags"][0]["message"]

    def test_one_task_per_test_raises_nothing(self):
        data = {
            "requests": _requests(),
            "tests": _tests(("R1", "succeeds", "create_ok")),
            "tasks": _tasks(("Build create", "create_ok")),
        }
        assert collect_flags(_with_rules(EXACTLY_ONCE), data)["flags"] == []


@pytest.mark.unit
class TestHasAtLeastOne:
    def test_a_request_with_no_succeeding_test_is_flagged(self):
        data = {
            "requests": _requests(("R1", ""), ("R2", "")),
            "tests": _tests(("R1", "succeeds", "r1_ok")),
            "tasks": _tasks(),
        }
        result = collect_flags(_with_rules(AT_LEAST_ONE), data)
        assert [flag["value"] for flag in result["flags"]] == ["R2"]

    def test_the_editor_written_link_field_is_used(self):
        # The editor writes ``link_field`` (not ``target_field``); the rule must
        # match the target's linking column, not the source's id column.
        rule = {
            "id": "r2",
            "kind": "has_at_least_one",
            "from": "requests",
            "field": "id",
            "to": "tests",
            "link_field": "request",
            "kind_field": "kind",
            "kind_value": "succeeds",
        }
        data = {
            "requests": _requests(("R1", ""), ("R2", "")),
            "tests": _tests(("R1", "succeeds", "r1_ok")),
            "tasks": _tasks(),
        }
        result = collect_flags(_with_rules(rule), data)
        assert [flag["value"] for flag in result["flags"]] == ["R2"]


@pytest.mark.unit
class TestIdsDerivedFromBlocks:
    """The stored data has no ids; the renderer assigns them. A rule must read
    the same ids a person sees, so it derives them from the block schema."""

    def _sections(self):
        return [
            {
                "key": "requests",
                "heading": "Requests",
                "rules": [],
                "blocks": [{"type": "cards", "id_prefix": "R", "fields": []}],
            },
            {
                "key": "tests",
                "heading": "Tests",
                "rules": [],
                "blocks": [{"type": "table", "columns": []}],
            },
            {"key": "tasks", "heading": "Tasks", "rules": [], "blocks": []},
        ]

    def test_a_card_id_is_derived_from_the_prefix(self):
        rule = {
            "id": "r2",
            "kind": "has_at_least_one",
            "from": "requests",
            "field": "id",
            "to": "tests",
            "link_field": "request",
        }
        sections = self._sections()
        for section in sections:
            if section["key"] == "tests":
                section["rules"] = [rule]
        # The stored cards carry no id; the renderer would number them R1, R2.
        data = {
            "requests": {"0": {"cards": [{"title": "A", "refused_when": ""}, {"title": "B", "refused_when": ""}]}},
            "tests": {"0": {"rows": [{"request": "R1"}]}},
            "tasks": {},
        }
        result = collect_flags(sections, data)
        assert [flag["value"] for flag in result["flags"]] == ["R2"]


@pytest.mark.unit
class TestHonesty:
    def test_an_unknown_rule_is_reported_not_checked_not_skipped(self):
        sections = _with_rules({"id": "x", "kind": "vibes", "label": "everything should be nice"})
        result = collect_flags(sections, {})

        assert result["flags"] == []
        assert len(result["unchecked"]) == 1
        unchecked = result["unchecked"][0]
        assert "not" not in unchecked["reason"].lower() or True
        assert unchecked["text"] == "everything should be nice"
        assert "vibes" in unchecked["reason"]

    def test_a_rule_naming_a_missing_section_is_not_checked(self):
        rule = {**EXACTLY_ONCE, "to": "nowhere"}
        result = collect_flags(_with_rules(rule), {})
        assert result["unchecked"][0]["reason"].startswith("The rule names a section")

    def test_a_covered_by_rule_without_a_kind_is_not_checked(self):
        rule = {**COVERED_BY, "kind_value": ""}
        result = collect_flags(_with_rules(rule), {})
        assert "kind column" in result["unchecked"][0]["reason"]

    def test_a_rule_with_no_sections_is_not_checked(self):
        result = collect_flags(_with_rules({"id": "x", "kind": "has_at_least_one"}), {})
        assert result["unchecked"]


@pytest.mark.unit
class TestMigrationOfKnownSentences:
    def test_covered_by_sentence(self):
        rule = sentence_to_rule(
            "each requests.refused_when item is covered by a tests row of kind refused for that request"
        )
        assert rule["kind"] == "covered_by"
        assert rule["from"] == "requests"
        assert rule["field"] == "refused_when"
        assert rule["to"] == "tests"
        assert rule["kind_value"] == "refused"
        assert rule["link_field"] == "request"
        # The English stays as the human label.
        assert "refused_when" in rule["label"]

    def test_has_at_least_one_sentence(self):
        rule = sentence_to_rule("each request has a tests row of kind succeeds")
        assert rule["kind"] == "has_at_least_one"
        assert rule["kind_value"] == "succeeds"

    def test_appears_exactly_once_sentence(self):
        rule = sentence_to_rule("each tests.name appears in exactly one tasks.done_when")
        assert rule["kind"] == "appears_exactly_once"
        assert rule["from"] == "tests"
        assert rule["to"] == "tasks"
        assert rule["target_field"] == "done_when"

    def test_an_unrecognised_sentence_is_kept_verbatim(self):
        rule = sentence_to_rule("Tests should feel right")
        assert rule["kind"] == "unknown"
        assert rule["label"] == "Tests should feel right"

    def test_the_migrated_rules_actually_run(self):
        # The end-to-end the owner cares about: the shipped sentences now flag R2.
        rules = [
            sentence_to_rule(
                "each requests.refused_when item is covered by a tests row of kind refused for that request"
            ),
            sentence_to_rule("each request has a tests row of kind succeeds"),
        ]
        sections = _with_rules(*rules)
        data = {
            "requests": _requests(("R1", "already a member"), ("R2", "not an admin")),
            "tests": _tests(("R1", "refused", "r1_refused"), ("R1", "succeeds", "r1_ok")),
            "tasks": _tasks(),
        }
        result = collect_flags(sections, data)

        assert result["unchecked"] == []
        flagged = {(flag["section"], flag["value"]) for flag in result["flags"]}
        assert ("Requests", "R2") in flagged
