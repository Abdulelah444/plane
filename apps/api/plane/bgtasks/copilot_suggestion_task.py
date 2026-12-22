# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Proactive agents: tell people a run has suggestions waiting.

A finished run can leave several proposal cards in the suggestion inbox. The
inbox is always there; what a rule opts into is the *nudge*:

* ``notification`` — one in-app ``Notification`` per reviewer, pointing at the
  inbox (``entity_name="copilot_suggestion"``) with the run's first few
  suggestions in its data.
* ``email`` — the same, plus one digest email per reviewer. Email needs the
  instance to have a mail server configured; without one the run is still
  delivered to the inbox and the notification, and the email is skipped.

The task is queued after the run's transaction commits (never inside it), and a
failure is logged: a notification problem must never surface as a failed run.
One email per run and reviewer is the whole digest — an agent that fires every
hour writes one email an hour, not one per suggestion.
"""

from __future__ import annotations

from celery import shared_task
from django.core.mail import EmailMultiAlternatives, get_connection

from plane.db.models import CopilotAgentRun, CopilotProposal, Notification, User
from plane.license.utils.instance_value import get_email_configuration
from plane.utils.ai_copilot import describe_action
from plane.utils.copilot_suggestions import inbox_path, MAX_DELIVERY_ITEMS, suggestion_recipients
from plane.utils.exception_logger import log_exception

NOTIFICATION_SENDER = "in_app:copilot:suggestion"


def _suggestion_rows(run) -> list[CopilotProposal]:
    """The run's still-open proposals, newest first, capped for the nudge."""
    return list(
        CopilotProposal.objects.filter(run=run, status=CopilotProposal.STATUS_PENDING)
        .select_related("rule", "user", "workspace")
        .order_by("created_at")[:MAX_DELIVERY_ITEMS]
    )


def _describe(row) -> str:
    """The same one-line description the approval card shows for a proposal."""
    try:
        return describe_action(row.user, row.workspace.slug, row.tool, row.arguments or {})
    except Exception:  # noqa: BLE001 - the nudge falls back to the tool's name
        return row.tool.replace("_", " ")


def _notification_data(run, rows, total_open: int, inbox_url: str) -> dict:
    return {
        "kind": "copilot_suggestion",
        "run_id": str(run.id),
        "rule_id": str(run.rule_id),
        "rule_name": run.rule.name,
        "trigger": run.trigger_summary,
        "count": total_open,
        "items": [{"proposal_id": str(row.id), "tool": row.tool, "description": _describe(row)} for row in rows],
        "url": inbox_url,
    }


def _send_digest(receiver: User, run, rows, total_open: int, inbox_url: str) -> bool:
    """Email one reviewer the run's digest. Returns False when email is off."""
    try:
        (
            EMAIL_HOST,
            EMAIL_HOST_USER,
            EMAIL_HOST_PASSWORD,
            EMAIL_PORT,
            EMAIL_USE_TLS,
            EMAIL_USE_SSL,
            EMAIL_FROM,
        ) = get_email_configuration()
    except Exception:  # noqa: BLE001 - an instance without email config has no digest
        return False
    if not EMAIL_HOST or not receiver.email:
        return False

    lines = [
        f"{run.rule.name} found {total_open} suggestion(s) waiting for you.",
        "",
        f"Why it ran: {run.trigger_summary or 'its schedule'}",
        "",
    ]
    for row in rows:
        lines.append(f"- {row.tool.replace('_', ' ')}")
    if total_open > len(rows):
        lines.append(f"- …and {total_open - len(rows)} more")
    lines += ["", f"Review and approve them in Plane: {inbox_url}"]

    try:
        connection = get_connection(
            host=EMAIL_HOST,
            port=EMAIL_PORT,
            username=EMAIL_HOST_USER,
            password=EMAIL_HOST_PASSWORD,
            use_tls=EMAIL_USE_TLS,
            use_ssl=EMAIL_USE_SSL,
        )
        message = EmailMultiAlternatives(
            subject=f"Plane: {run.rule.name} has suggestions for you",
            body="\n".join(lines),
            from_email=EMAIL_FROM,
            to=[receiver.email],
            connection=connection,
        )
        message.send()
        return True
    except Exception as exc:  # noqa: BLE001 - a mail server problem is not a run failure
        log_exception(exc)
        return False


@shared_task(name="plane.copilot.deliver_suggestions")
def deliver_suggestions(run_id):
    """Deliver a finished run's suggestions to the people who can act on them."""
    try:
        run = CopilotAgentRun.objects.select_related("rule", "rule__workspace", "rule__owner").filter(pk=run_id).first()
        if run is None:
            return
        rule = run.rule
        delivery = rule.delivery or "inbox"
        if delivery == "inbox":
            return

        rows = _suggestion_rows(run)
        if not rows:
            return
        total_open = CopilotProposal.objects.filter(run=run, status=CopilotProposal.STATUS_PENDING).count()
        recipients = suggestion_recipients(rule.workspace, rule.owner_id)
        if not recipients:
            return

        workspace = rule.workspace
        inbox_url = inbox_path(workspace)
        data = _notification_data(run, rows, total_open, inbox_url)

        # Notification first: cheap, and it is what a person actually reads.
        Notification.objects.bulk_create(
            [
                Notification(
                    workspace=workspace,
                    project=rule.project,
                    data=data,
                    entity_identifier=run.id,
                    entity_name="copilot_suggestion",
                    title=f"{rule.name} has {total_open} suggestion(s) for you",
                    message={"title": rule.name, "message": f"{total_open} suggestion(s) waiting"},
                    message_html="<p></p>",
                    sender=NOTIFICATION_SENDER,
                    triggered_by=rule.owner,
                    receiver_id=receiver_id,
                )
                for receiver_id in recipients
            ],
            batch_size=100,
        )

        if delivery == "email":
            for receiver in User.objects.filter(pk__in=recipients, is_active=True):
                _send_digest(receiver, run, rows, total_open, inbox_url)
    except Exception as exc:  # noqa: BLE001 - delivery must never break the run
        log_exception(exc)
