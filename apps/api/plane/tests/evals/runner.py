# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Run the copilot eval scenarios against a real model and score them.

The model comes from the environment, never from a database row::

    PLANE_EVAL_BASE_URL   OpenAI-compatible base URL (http://host/v1)
    PLANE_EVAL_MODEL      model name to request
    PLANE_EVAL_API_KEY    provider key

Set those three and run ``uv run pytest plane/tests/evals --run-eval -s`` (or
``uv run python manage.py run_evals``). Each scenario seeds its own workspace +
project ("SCR") + two work items, sends one prompt through the real turn loop,
grades the events, and the report prints pass rates and writes
``apps/api/plane/tests/evals/report.json``.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from datetime import datetime
from uuid import uuid4

from django.db import transaction
from django.utils import timezone

from plane.utils import ai_copilot
from plane.utils.ai_provider import ResolvedAIProvider

from .graders import grade
from .scenarios import SCENARIOS, Scenario
from .judge import judge_final_answer, resolve_judge_provider

REPORT_PATH = os.path.join(os.path.dirname(__file__), "report.json")


@dataclass
class EvalContext:
    provider: ResolvedAIProvider
    user: object
    slug: str
    project_id: str


def resolve_provider() -> ResolvedAIProvider:
    """Build the eval provider from env, raising a clear error when unset."""
    base_url = os.environ.get("PLANE_EVAL_BASE_URL")
    model = os.environ.get("PLANE_EVAL_MODEL")
    api_key = os.environ.get("PLANE_EVAL_API_KEY", "")
    if not base_url or not model:
        raise RuntimeError(
            "Eval model not configured: set PLANE_EVAL_BASE_URL, PLANE_EVAL_MODEL and (optionally) PLANE_EVAL_API_KEY."
        )
    return ResolvedAIProvider(base_url=base_url, model=model, api_key=api_key, label="eval", source="user")


def _seed(user):
    """Create one fresh workspace + project + work items for a scenario.

    Everything is created inside one transaction so a scenario can never leak
    data into the next. The project identifier is always "SCR", so the
    argument expectations (``project_id: "SCR"``, ``identifier: "SCR-1"``) hold
    regardless of the workspace slug.
    """
    from plane.db.models import Issue, Project, ProjectMember, Workspace, WorkspaceMember

    suffix = uuid4().hex[:10]
    workspace = Workspace.objects.create(name=f"Eval {suffix}", slug=f"eval-{suffix}", owner=user)
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=20, is_active=True)
    project = Project.objects.create(name="Scripted", identifier="SCR", workspace=workspace)
    ProjectMember.objects.create(workspace=workspace, project=project, member=user, role=20, is_active=True)
    Issue.objects.create(
        project=project,
        workspace=workspace,
        name="Tenancy plan",
        description_html="<h2>Tenancy</h2><p>Membership module for the workspace.</p>",
        created_by=user,
    )
    Issue.objects.create(
        project=project,
        workspace=workspace,
        name="Setup CI",
        description_html="<p>Stand up the continuous integration pipeline.</p>",
        created_by=user,
    )
    return workspace, project


def run_scenario(scenario: Scenario, context: EvalContext, *, judge=None) -> dict:
    """Send one prompt through the real turn loop and grade the events."""
    events = list(
        ai_copilot.propose_turn(
            context.provider,
            context.user,
            context.slug,
            [{"role": "user", "content": scenario.prompt}],
            context={"project": {"id": context.project_id}} if scenario.with_project else None,
        )
    )
    result = grade(scenario, events)
    # The optional LLM judge adds a qualitative score to the final answer only;
    # it never affects the deterministic rule-based pass/fail.
    result["judge"] = judge_final_answer(judge, scenario.id, scenario.prompt, result["text"])
    return result


def run_all(scenarios: tuple[Scenario, ...] = SCENARIOS, *, user_factory=None, quiet=False) -> list[dict]:
    """Run every scenario and return the graded results.

    ``user_factory`` returns a fresh user per scenario (defaults to the Django
    ``User`` model with a unique email). Only used from within a pytest
    ``django_db`` test or a management command with a live database.
    """
    from plane.db.models import User

    provider = resolve_provider()
    judge = resolve_judge_provider()
    make_user = user_factory or (
        lambda i: User.objects.create(email=f"eval-{uuid4().hex[:8]}@plane.so", first_name="Eval")
    )

    results = []
    for index, scenario in enumerate(scenarios):
        started = time.monotonic()
        try:
            with transaction.atomic():
                user = make_user(index)
                workspace, project = _seed(user)
                context = EvalContext(provider=provider, user=user, slug=workspace.slug, project_id=str(project.id))
                result = run_scenario(scenario, context, judge=judge)
                result["user_email"] = user.email
                result["latency_seconds"] = round(time.monotonic() - started, 2)
        except Exception as exc:  # noqa: BLE001 - one bad scenario must not end the run
            result = {
                "id": scenario.id,
                "kind": scenario.kind,
                "passed": False,
                "checks": [{"axis": "run", "ok": False, "detail": f"{exc.__class__.__name__}: {str(exc)[:300]}"}],
                "text": "",
                "latency_seconds": round(time.monotonic() - started, 2),
            }
        results.append(result)
        if not quiet:
            print(f"  {result['id']}: {'PASS' if result['passed'] else 'FAIL'}")
    return results


def summarize(results: list[dict]) -> dict:
    passed = sum(1 for result in results if result["passed"])
    total = len(results)
    return {
        "run_at": datetime.now(timezone.utc).isoformat(),
        "model": resolve_provider().model,
        "total": total,
        "passed": passed,
        "failed": total - passed,
        "pass_rate": round(passed / total, 4) if total else 0.0,
        "results": results,
    }


def print_report(results: list[dict]) -> None:
    summary = summarize(results)
    print("\nCopilot eval summary")
    print(f"  model:     {summary['model']}")
    print(f"  scenarios: {summary['total']}")
    print(f"  passed:    {summary['passed']}")
    print(f"  failed:    {summary['failed']}")
    print(f"  pass rate: {summary['pass_rate'] * 100:.1f}%")
    for result in results:
        if result["passed"]:
            continue
        print(f"  FAIL {result['id']}")
        for check in result["checks"]:
            if not check["ok"]:
                print(f"        [{check['axis']}] {check['detail']}")


def write_report(results: list[dict], path: str = REPORT_PATH) -> str:
    summary = summarize(results)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2)
    return path