# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Rule-based grading for one copilot eval scenario.

Grading is three axes, each independently checked so a report can show exactly
what a scenario failed on:

* **tool choice** — the model ran (read kind) or proposed (write kind) the
  expected tool;
* **arguments** — that call's arguments satisfy the expected values (literal
  equality, ``{"contains": ...}`` substring, or a list any-of);
* **final answer** — the closing text contains every ``contains`` substring and
  none of the ``not_contains`` substrings.

An optional LLM judge (see ``judge.py``) can add a qualitative score to the
final answer, but rule checks alone are deterministic and always run.
"""

from __future__ import annotations

from .scenarios import Scenario


def _arg_satisfies(actual, expected) -> bool:
    """Whether one expected argument value is satisfied by the actual value."""
    if isinstance(expected, dict):
        if "contains" in expected:
            return str(expected["contains"]) in str(actual)
        # Other dict specs: every key's expectation must be met on the actual.
        if isinstance(actual, dict):
            return all(_arg_satisfies(actual.get(key), value) for key, value in expected.items())
        return False
    if isinstance(expected, (list, tuple)):
        # Any-of: satisfy at least one alternative.
        return any(_arg_satisfies(actual, alternative) for alternative in expected)
    if isinstance(expected, (str, int, float, bool)) and isinstance(actual, (str, int, float, bool)):
        return str(actual).strip() == str(expected) or actual == expected
    return actual == expected


def _arguments_match(arguments: dict, expectations: dict) -> list[str]:
    """Return the list of failed argument checks (empty when all pass)."""
    failures = []
    for key, expected in expectations.items():
        actual = arguments.get(key)
        if not _arg_satisfies(actual, expected):
            failures.append(f"{key}: expected {expected!r}, got {actual!r}")
    return failures


def _matching_call(scenario: Scenario, events: list[dict]):
    """The tool call that matters: a read's ``tool_result`` or a write's proposal.

    Returns ``(arguments, kind_ok)``.
    """
    if scenario.kind == "read":
        for event in events:
            if event.get("type") == "tool_result" and event.get("tool") == scenario.expect_tool:
                return event.get("arguments") or {}, True
        return None, False
    for event in events:
        if event.get("type") == "tool_call_proposed":
            action = event.get("action") or {}
            if action.get("tool") == scenario.expect_tool:
                return action.get("arguments") or {}, True
    return None, False


def _final_text(events: list[dict]) -> str:
    text = []
    for event in events:
        if event.get("type") == "text_delta":
            text.append(event.get("text") or "")
    return "".join(text)


def grade(scenario: Scenario, events: list[dict]) -> dict:
    """Grade one scenario's events; returns a pass/fail dict of check results."""
    checks = []
    passed = True

    arguments, tool_ok = _matching_call(scenario, events)
    checks.append({"axis": "tool_choice", "ok": tool_ok, "detail": scenario.expect_tool})
    passed = passed and tool_ok

    if scenario.expect_arguments is not None and arguments is not None:
        failures = _arguments_match(arguments, scenario.expect_arguments)
        checks.append(
            {
                "axis": "arguments",
                "ok": tool_ok and not failures,
                "detail": "; ".join(failures) if failures else "all arguments matched",
            }
        )
        passed = passed and (tool_ok and not failures)

    if scenario.expect_final is not None:
        text = _final_text(events)
        contains = scenario.expect_final.get("contains") or []
        not_contains = scenario.expect_final.get("not_contains") or []
        missing = [phrase for phrase in contains if phrase not in text]
        present = [phrase for phrase in not_contains if phrase in text]
        final_ok = not missing and not present
        detail = ""
        if missing:
            detail += f"missing {missing!r}; "
        if present:
            detail += f"unexpectedly present {present!r}; "
        checks.append({"axis": "final_answer", "ok": final_ok, "detail": detail or "final answer matched"})
        passed = passed and final_ok

    return {"id": scenario.id, "kind": scenario.kind, "passed": passed, "checks": checks, "text": _final_text(events)}