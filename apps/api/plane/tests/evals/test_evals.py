# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Pytest entry point for the copilot eval suite.

Skipped by default (see ``conftest.py``). Run it against a real model with::

    PLANE_EVAL_BASE_URL=... PLANE_EVAL_MODEL=... PLANE_EVAL_API_KEY=... \
      uv run pytest plane/tests/evals --run-eval -s

It seeds each scenario, runs the real turn loop, grades the results, prints the
pass rate and writes ``report.json``. Set ``PLANE_EVAL_MIN_PASS_RATE`` (0.0–1.0)
to also gate on a minimum pass rate for nightly runs.
"""

import os

import pytest

from .runner import print_report, run_all, write_report

pytestmark = pytest.mark.eval


@pytest.mark.django_db
def test_eval_suite():
    results = run_all(quiet=True)
    print_report(results)
    write_report(results)

    min_rate_raw = os.environ.get("PLANE_EVAL_MIN_PASS_RATE")
    if min_rate_raw:
        from .runner import summarize

        summary = summarize(results)
        min_rate = float(min_rate_raw)
        assert summary["pass_rate"] >= min_rate, (
            f"eval pass rate {summary['pass_rate'] * 100:.1f}% below required {min_rate * 100:.1f}%"
        )