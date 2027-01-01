# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Run a template generation in the app's background worker.

The generation job used to run in a daemon thread inside the API process, which
died with a restart and left the run "running" forever. It now runs as a Celery
task on a dedicated queue, so a run survives an API restart: the worker keeps
going, and the run row is the job's whole state.

The task re-resolves the acting user's provider inside the worker (a provider
holds a decrypted key and cannot be serialized), exactly as the copilot turn
task does.
"""

from __future__ import annotations

from celery import shared_task
from django.db import close_old_connections

from plane.db.models import TemplateGeneration, User
from plane.utils.ai_provider import AIProviderError, resolve_provider
from plane.utils.exception_logger import log_exception
from plane.utils.template_generation_job import run_generation


@shared_task(name="plane.template_generation.run")
def run_template_generation(generation_id: str) -> None:
    """Celery entry point: run one prepared generation to completion."""
    close_old_connections()
    try:
        generation = TemplateGeneration.objects.filter(pk=generation_id).first()
        if generation is None:
            return
        user = generation.created_by
        if user is None or not getattr(user, "is_authenticated", False):
            user = User.objects.filter(pk=generation.created_by_id).first()
        try:
            provider = resolve_provider(user, task="sections")
        except AIProviderError as exc:
            TemplateGeneration.objects.filter(pk=generation_id).update(
                status="failed", error=str(exc)[:300]
            )
            return
        run_generation(str(generation_id), provider)
    except Exception as exc:  # noqa: BLE001 - a failing job must still record itself
        log_exception(exc)
        try:
            TemplateGeneration.objects.filter(pk=generation_id).update(status="failed", error=str(exc)[:500])
        except Exception:  # noqa: BLE001 - never mask the original failure
            pass
    finally:
        close_old_connections()


@shared_task(name="plane.template_generation.regenerate_section")
def regenerate_template_section(generation_id: str, section_key: str) -> None:
    """Celery entry point: regenerate one section of a run from its stored source.

    The same single-section path the window's per-section Regenerate uses, run in
    the background worker so a Copilot-started regenerate never blocks the chat
    turn. The run row is the job's state; the section's status is written as it
    lands and the run's flags/open items are refreshed afterwards.
    """
    close_old_connections()
    try:
        generation = TemplateGeneration.objects.filter(pk=generation_id).first()
        if generation is None:
            return
        user = generation.created_by
        if user is None or not getattr(user, "is_authenticated", False):
            user = User.objects.filter(pk=generation.created_by_id).first()
        try:
            provider = resolve_provider(user, task="sections")
        except AIProviderError as exc:
            TemplateGeneration.objects.filter(pk=generation_id).update(
                status="failed", error=str(exc)[:300]
            )
            return
        from plane.app.views.template_generation import regenerate_section

        regenerate_section(generation, section_key, provider)
    except Exception as exc:  # noqa: BLE001 - a failing job must still record itself
        log_exception(exc)
    finally:
        close_old_connections()
