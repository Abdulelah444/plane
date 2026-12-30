# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Render a copilot chat as one plain, pasteable Markdown transcript.

The panel's transcript is more than the messages: each assistant turn carries
the approval cards it proposed (with their decision and the result the write
returned), the read-tool lookups behind its answer, a failure reason, and a
trace id. None of that is in ``content``, and all of it is exactly what a
person needs when they paste a chat into another assistant to debug it.

This module is pure formatting: it takes the already-loaded session, its
message rows and its proposals and returns a string. It never touches the
database, so the export endpoint is a thin reader around it.

Shape (what the user gets)::

    # Copilot chat: <title>

    - Exported: ...
    - Session: ...
    - Messages: ...

    ---

    ## 👤 User
    <content>

    ## 🤖 Assistant
    <content>

    #### 🔧 Tool call: `create_module` — applied
    - Description: Create module Alpha
    - Arguments:
    ```json
    {...}
    ```
    - Result:
    ```json
    {...}
    ```

    #### 📄 Tool result: `get_project_context`
    - Arguments:
    ```json
    {...}
    ```
    - Output:
    ```json
    {...}
    ```

    > ⚠️ Turn failed: provider timed out

    <sub>trace `abc...`</sub>
"""

import json
from datetime import datetime, timezone as dt_timezone

# The card states the panel renders, mapped to the sentence the transcript uses
# for each one. A card carries the client's own status when no proposal row
# backs it, so the two vocabularies are merged into one.
CARD_STATUS_LABELS = {
    "pending": "pending",
    "waiting": "waiting for approval",
    "approved": "approved",
    "applied": "applied",
    "rejected": "rejected",
    "skipped": "skipped",
    "failed": "failed",
    "expired": "expired",
}

MAX_PAYLOAD_CHARS = 4000


def _json_block(value) -> str:
    """A compact, readable JSON rendering, never cut mid-word.

    A huge result is kept whole inside a collapsible ``<details>`` section, so the
    export contains the full text while staying readable: the summary line states
    the size, and the body holds every character. Titles are never truncated.
    """
    try:
        text = json.dumps(value, indent=2, sort_keys=True, default=str, ensure_ascii=False)
    except (TypeError, ValueError):
        text = str(value)
    if len(text) <= MAX_PAYLOAD_CHARS:
        return text
    summary = f"Full result ({len(text):,} characters) — click to expand"
    return f"<details>\n<summary>{summary}</summary>\n\n{text}\n\n</details>"


def _fenced(body: str, language: str = "") -> str:
    """Fence ``body`` with more backticks than it contains, so nested code survives."""
    longest = 0
    run = 0
    for char in body:
        run = run + 1 if char == "`" else 0
        longest = max(longest, run)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{language}\n{body}\n{fence}"


def _status_label(status) -> str:
    return CARD_STATUS_LABELS.get(status or "", status or "unknown")


def _tool_call_block(card: dict) -> str:
    tool = card.get("tool") or "unknown_tool"
    lines = [f"#### 🔧 Tool call: `{tool}` — {_status_label(card.get('status'))}"]
    if card.get("description"):
        lines.append(f"- Description: {card['description']}")
    if card.get("proposed_at"):
        lines.append(f"- Proposed: {card['proposed_at']}")
    if card.get("expires_at"):
        lines.append(f"- Expires: {card['expires_at']}")
    if isinstance(card.get("arguments"), dict) and card["arguments"]:
        lines.append("- Arguments:")
        lines.append(_fenced(_json_block(card["arguments"]), "json"))
    if card.get("edited_arguments"):
        lines.append("- Edited arguments (what actually ran):")
        lines.append(_fenced(_json_block(card["edited_arguments"]), "json"))
    if card.get("preview_diff"):
        preview = card["preview_diff"]
        body = preview if isinstance(preview, str) else _json_block(preview)
        lines.append("- Preview:")
        lines.append(_fenced(body))
    if card.get("error"):
        lines.append(f"- Error: {card['error']}")
    if isinstance(card.get("result"), dict) and card["result"]:
        lines.append("- Result:")
        lines.append(_fenced(_json_block(card["result"]), "json"))
    if card.get("undone"):
        lines.append("- This change was undone afterwards.")
    return "\n".join(lines)


def _tool_result_block(entry: dict) -> str:
    tool = entry.get("tool") or "unknown_tool"
    lines = [f"#### 📄 Tool result: `{tool}`"]
    if isinstance(entry.get("arguments"), dict) and entry["arguments"]:
        lines.append("- Arguments:")
        lines.append(_fenced(_json_block(entry["arguments"]), "json"))
    lines.append("- Output:")
    lines.append(_fenced(_json_block(entry.get("result") or {}), "json"))
    return "\n".join(lines)


def format_session_transcript(session, messages, proposals=None, exported_at=None) -> str:
    """One chat as Markdown: every message, tool call, tool result and error.

    ``messages`` are the session's ``CopilotMessage`` rows in sequence order, and
    ``proposals`` (optional) map a proposal id to the proposal, so a card whose
    id is a real proposal is exported with the server's authoritative status,
    edited arguments and result rather than whatever the client last painted.
    """
    proposals = proposals or {}
    exported_at = exported_at or datetime.now(tz=dt_timezone.utc)
    title = session.custom_title or session.title or "Untitled chat"

    from plane.db.models import CopilotProposal

    out = [f"# Copilot chat: {title}", ""]
    meta = [
        f"- Exported: {exported_at.isoformat(timespec='seconds')}",
        f"- Session: `{session.id}`",
        f"- Messages: {len(messages)}",
    ]
    if session.is_archived:
        meta.append("- This chat is archived.")
    if session.summary and session.summary_message_count:
        meta.append(f"- Earlier messages were summarized for the model ({session.summary_message_count} messages).")
    out.extend(meta)
    out.extend(["", "---", ""])

    if not messages:
        out.extend(["_This chat has no messages._", ""])

    for message in messages:
        heading = "## 👤 User" if message.role == "user" else "## 🤖 Assistant"
        out.append(heading)
        out.append("")
        if message.content.strip():
            out.append(message.content.rstrip())
            out.append("")

        for card in message.cards if isinstance(message.cards, list) else []:
            if not isinstance(card, dict):
                continue
            card = dict(card)
            proposal = proposals.get(str(card.get("id") or ""))
            if proposal is not None:
                card["status"] = proposal.status
                if isinstance(proposal.edited_arguments, dict) and proposal.edited_arguments:
                    card["edited_arguments"] = proposal.edited_arguments
                if isinstance(proposal.preview_diff, dict) and proposal.preview_diff:
                    card["preview_diff"] = proposal.preview_diff.get("summary") or proposal.preview_diff
                if isinstance(proposal.result, dict) and proposal.result:
                    card["result"] = proposal.result
                if proposal.status == CopilotProposal.STATUS_FAILED and isinstance(proposal.result, dict):
                    card["error"] = proposal.result.get("error")
                if proposal.undone_at is not None:
                    card["undone"] = True
            out.append(_tool_call_block(card))
            out.append("")

        for entry in message.tool_results if isinstance(message.tool_results, list) else []:
            if not isinstance(entry, dict):
                continue
            out.append(_tool_result_block(entry))
            out.append("")

        # The model's own view of the turn: the running summary it was given
        # instead of the earliest messages, and the screen context it saw. Both
        # explain why an answer came out the way it did, so a debugging paste is
        # not complete without them.
        meta = message.turn_meta if isinstance(message.turn_meta, dict) else {}
        if meta.get("summary"):
            out.append("#### 📝 Conversation summary the model was given")
            out.append("")
            out.append(str(meta["summary"]).rstrip())
            out.append("")
        if meta.get("screen"):
            out.append("#### 🖥️ Screen context the model was given")
            out.append(_fenced(_json_block(meta["screen"]), "json"))
            out.append("")

        if message.error:
            out.append(f"> ⚠️ Turn failed: {message.error}")
            out.append("")
        if message.trace_id:
            out.append(f"<sub>trace `{message.trace_id}`</sub>")
            out.append("")

    if session.summary and session.summary_message_count:
        out.extend(
            [
                "---",
                "",
                f"## 📝 Conversation summary (covers the first {session.summary_message_count} messages)",
                "",
                session.summary.rstrip(),
                "",
            ]
        )
    return "\n".join(out).rstrip() + "\n"
