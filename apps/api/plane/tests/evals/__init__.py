# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The Copilot eval suite: scripted scenarios graded against a real model.

Run manually or nightly; it never runs in the normal suite (see ``conftest.py``).
Each scenario seeds data, sends one user prompt through the real Copilot turn
loop, then grades the result on tool choice, tool arguments and the final
answer, with an optional LLM judge. ``runner`` prints pass rates and writes a
summary report.
"""