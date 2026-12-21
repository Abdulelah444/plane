# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Skip the copilot eval suite unless ``--run-eval`` is passed.

The eval suite talks to a real, network-reachable model and is therefore never
part of the normal backend suite. Passing ``--run-eval`` (together with the
``PLANE_EVAL_*`` environment variables naming the model) opts in; everything
else stays offline and deterministic.

Only tests carrying the ``eval`` marker are skipped, so loading this conftest
alongside a larger run never affects the rest of the suite.
"""

import pytest


def pytest_addoption(parser):
    parser.addoption(
        "--run-eval",
        action="store_true",
        default=False,
        help="Run the copilot eval suite against a real model (needs PLANE_EVAL_* env).",
    )


def pytest_collection_modifyitems(config, items):
    if config.getoption("--run-eval"):
        return
    skip = pytest.mark.skip(
        reason="copilot eval: pass --run-eval (and set PLANE_EVAL_MODEL / PLANE_EVAL_BASE_URL / PLANE_EVAL_API_KEY) "
        "to run against a real model"
    )
    for item in items:
        if item.get_closest_marker("eval"):
            item.add_marker(skip)