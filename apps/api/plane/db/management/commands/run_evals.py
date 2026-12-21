# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""``manage.py run_evals`` — run the copilot eval suite and print pass rates.

A thin wrapper over the pytest eval entry point: it runs the suite with the
test settings (so seeding hits the isolated test database, never a dev DB) and
``--run-eval``, which opts into the real model. Configure the model through the
``PLANE_EVAL_*`` environment variables first.
"""

import os
import subprocess
import sys

from django.core.management.base import BaseCommand

EVAL_TEST_DIR = "plane/tests/evals"


class Command(BaseCommand):
    help = "Run the copilot eval suite against a real model and print pass rates."

    def add_arguments(self, parser):
        parser.add_argument(
            "--fail-under",
            metavar="RATE",
            type=float,
            default=None,
            help="Exit non-zero when the pass rate is below RATE (0.0-1.0).",
        )

    def handle(self, *args, **options):
        if not os.environ.get("PLANE_EVAL_BASE_URL") or not os.environ.get("PLANE_EVAL_MODEL"):
            self.stderr.write(
                self.style.ERROR(
                    "Eval model not configured: set PLANE_EVAL_BASE_URL, PLANE_EVAL_MODEL and (optionally) "
                    "PLANE_EVAL_API_KEY."
                )
            )
            sys.exit(2)

        args = [
            sys.executable,
            "-m",
            "pytest",
            EVAL_TEST_DIR,
            "--run-eval",
            "-s",
            "-p",
            "no:cacheprovider",
        ]
        env = dict(os.environ)
        if options["fail_under"] is not None:
            env["PLANE_EVAL_MIN_PASS_RATE"] = str(options["fail_under"])

        returncode = subprocess.call(args, env=env)
        sys.exit(returncode)