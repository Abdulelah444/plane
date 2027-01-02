# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Proactive agents: intake triage and the duplicate guard (card 50).

Two shipped agents make new requests arrive pre-sorted and stop the same bug
being filed twice. Both are suggest-only, and both are deterministic where it
matters: the *similarity score* and the *likely duplicate* are computed here,
without a model, so "looks like PROJ-42" is the same answer whether a provider
is reachable or not. The model, when it runs, may only write the cleaned-up
title and description on top of that fixed set of pills; it never decides
*which* work item is the duplicate.

* **Intake triage** (`intake_item.created`) — for a new inbox item, propose a
  priority, labels and an assignee (when the project's options are unambiguous:
  a single default assignee, a single open cycle), reuse the submitter's
  cleaned-up title and description, and — when a near-identical item exists —
  propose marking the intake item a duplicate of it. The intake tools (card 32)
  carry each proposal out only when a person approves it.
* **Duplicate guard** (`work_item.created`) — for any new work item, find the
  most similar existing ones and propose a comment that names the older item by
  identifier ("Looks like this may duplicate PROJ-42…"), so a reviewer can
  relate or close one of them.

Similarity
----------
With **search by meaning** on and an embedding model ready, the neighbour is
found with :func:`plane.utils.copilot_search.find_similar` and scored by cosine
similarity. With it off (or no model), the guard falls back to full-text
candidates scored by how much of the new item's title and description the
candidate shares. Either way the score is compared to the project's cut-off
(:data:`DEFAULT_SIMILARITY_CUTOFF` unless the project sets one), and a match
*below* the cut-off is never proposed.

Thresholds live in the project's own agent settings
(``Project.ai_settings["agents"]``), so a project can tune how eager its guard
is and which fields intake triage proposes — see :func:`triage_fields`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Optional

from django.utils import timezone

from plane.db.models import Issue, IssueComment
from plane.utils import copilot_embedding, copilot_search
from plane.utils.copilot_agent_builtins import project_agents_settings
from plane.utils.copilot_project_settings import exclude_out_of_meaning_search
from plane.utils.exception_logger import log_exception

# The built-ins whose run behaviour this module owns.
TRIAGE_KEY = "intake_triage"
DUPLICATE_GUARD_KEY = "duplicate_guard"

# The write tier each built-in may draw its proposals from. Both are mutating
# but non-destructive: triage edits/accepts an intake item, the guard only
# comments. Anything outside this list (or anything destructive) is skipped even
# if a rule lists it, because the behaviour here is fixed, not model-chosen.
TRIAGE_TOOLS = frozenset({"update_work_item", "accept_intake_item", "mark_intake_duplicate"})
DUPLICATE_GUARD_TOOLS = frozenset({"add_work_item_comment"})

# How similar two items must be before the guard calls it a likely duplicate.
# Cosine similarity runs 0..1; 0.82 is deliberately high so a generic bug title
# ("Login is broken") is not linked to every other login report. A project can
# set its own (``Project.ai_settings["agents"]["similarity_cutoff"]``).
DEFAULT_SIMILARITY_CUTOFF = 0.82
MIN_SIMILARITY_CUTOFF = 0.0
MAX_SIMILARITY_CUTOFF = 1.0

# Which fields intake triage proposes (a project setting). The cleaned-up title
# and description are only proposed when their field is listed.
DEFAULT_TRIAGE_FIELDS = ("priority", "labels", "assignee", "duplicate")
TRIAGE_FIELD_CHOICES = ("priority", "labels", "assignee", "duplicate", "title", "description")

# How many neighbours a selection asks for before the cut-off is applied. The
# guard shows only the best match; asking for a handful keeps the query cheap
# while still finding one above the cut-off when the very nearest is the item
# itself (which it always is).
NEIGHBOUR_LIMIT = 5

# How many text tokens of a title/description the fallback scorer compares.
MAX_FALLBACK_TOKENS = 60

# Words too common to say two titles are about the same thing.
_STOPWORDS = frozenset(
    """
    a an and are as at be but by can do does for from has have how i if in into is it its
    me my no not of on or our so that the their them then there these they this to too
    up was we were what when where which who why will with you your not cannot cant dont
    """.split()
)

_WORD = re.compile(r"[a-z0-9]+")


# ---------------------------------------------------------------------------
# Project settings (thresholds and which fields to suggest)
# ---------------------------------------------------------------------------


def similarity_cutoff(project=None) -> float:
    """How similar two items must be to count as a duplicate here.

    A project may set its own ``similarity_cutoff`` (0..1); a value that is
    missing, not a number or outside the range falls back to
    :data:`DEFAULT_SIMILARITY_CUTOFF`, so a bad setting can never make the guard
    flag everything or nothing.
    """
    raw = project_agents_settings(project).get("similarity_cutoff") if project is not None else None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_SIMILARITY_CUTOFF
    if not (MIN_SIMILARITY_CUTOFF <= value <= MAX_SIMILARITY_CUTOFF):
        return DEFAULT_SIMILARITY_CUTOFF
    return value


def triage_fields(project=None) -> list[str]:
    """Which fields intake triage proposes here (project setting, defaults below).

    An unknown field name is dropped rather than trusted, so a hand-edited
    setting cannot make triage propose something it has no pill for.
    """
    raw = project_agents_settings(project).get("triage_fields") if project is not None else None
    if not isinstance(raw, list):
        return list(DEFAULT_TRIAGE_FIELDS)
    fields = [field for field in raw if isinstance(field, str) and field in TRIAGE_FIELD_CHOICES]
    return fields


# ---------------------------------------------------------------------------
# Similarity: the deterministic part
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Neighbour:
    """One item that looks like the subject, with how sure the guard is."""

    issue_id: str
    identifier: str
    name: str
    score: float
    snippet: str
    # ``meaning`` (vector) or ``text`` (full-text fallback).
    matched: str

    def to_payload(self) -> dict:
        return {
            "id": self.issue_id,
            "identifier": self.identifier,
            "name": self.name,
            "score": round(self.score, 4),
            "snippet": self.snippet,
            "matched": self.matched,
        }


def _tokens(text: str) -> set[str]:
    words = _WORD.findall((text or "").lower())
    return {word for word in words if word not in _STOPWORDS and len(word) > 1}


def text_similarity(left: str, right: str) -> float:
    """How much of ``left``'s wording ``right`` repeats (0..1).

    A containment score, not Jaccard: a short new report that is entirely
    contained in a longer, detailed one is a duplicate, even though the longer
    one has many words the short one lacks. Symmetric in effect because it is
    computed against the shorter text's tokens.
    """
    left_tokens = _tokens(left)
    right_tokens = _tokens(right)
    if not left_tokens or not right_tokens:
        return 0.0
    shared = left_tokens & right_tokens
    if not shared:
        return 0.0
    return len(shared) / min(len(left_tokens), len(right_tokens))


def _issue_text(issue) -> str:
    name = getattr(issue, "name", "") or ""
    body = getattr(issue, "description_stripped", "") or ""
    return f"{name}\n{body}".strip()


def _contains_identifier(text: str, identifier: str) -> bool:
    if not identifier:
        return False
    return identifier.lower() in (text or "").lower()


def _mentions(candidate: Issue, identifiers: Iterable[str]) -> bool:
    """Whether anyone already said "this looks like PROJ-42" on ``candidate``.

    A guard that re-proposes the same link on every edit is noise. Checking the
    candidate's own comments makes the check independent of which rule, owner or
    run proposed it.
    """
    wanted = [identifier.lower() for identifier in identifiers if identifier]
    if not wanted:
        return False
    comments = IssueComment.objects.filter(issue=candidate, deleted_at__isnull=True).values_list(
        "comment_stripped", flat=True
    )
    for body in comments:
        lowered = (body or "").lower()
        if any(identifier in lowered for identifier in wanted):
            return True
    return False


def _meaning_neighbours(issue: Issue, *, user=None, project=None) -> Optional[list[Neighbour]]:
    """The vector neighbours of ``issue``, or ``None`` when not available.

    ``None`` (search by meaning off, no model, no index, a broken embedder) tells
    the caller to fall back to full text. An empty list is a real answer: the
    index is on, nothing is close enough.

    The scoring is :func:`plane.utils.copilot_search.find_similar`'s, but read
    directly from the embeddings: ``find_similar`` goes through
    ``Issue.issue_objects``, which deliberately hides triage-state items, and an
    intake item is exactly what triage has to compare.
    """
    from plane.db.models import CopilotEmbedding, EmbeddingModel

    workspace = issue.project.workspace if issue.project_id else None
    if workspace is None or not copilot_embedding.search_by_meaning_enabled(workspace):
        return None
    model = EmbeddingModel.objects.filter(status=EmbeddingModel.STATUS_READY).first()
    if model is None:
        return None
    user = user if user is not None else issue.created_by
    text = _issue_text(issue)
    try:
        query_vector = copilot_embedding.embed(model, [text])[0]
    except Exception as exc:  # noqa: BLE001 - a broken model falls back to text
        log_exception(exc)
        return None

    rows = CopilotEmbedding.objects.filter(
        workspace__slug=workspace.slug,
        entity_type=CopilotEmbedding.ENTITY_WORK_ITEM,
        model_key=model.name,
        deleted_at__isnull=True,
        project_id=issue.project_id,
    ).exclude(entity_id=issue.id)
    # A project admin may leave their project out of search by meaning.
    rows = exclude_out_of_meaning_search(rows)
    scored: dict[str, tuple[float, str]] = {}
    for row in rows:
        score = copilot_search._cosine(query_vector, row.embedding or [])
        if score <= 0:
            continue
        entity = str(row.entity_id)
        best = scored.get(entity)
        if best is None or score > best[0]:
            scored[entity] = (score, (row.chunk_text or "")[:200])

    accessible = {
        str(pk)
        for pk in Issue.objects.filter(
            copilot_search._issue_access(user, workspace.slug),
            project_id=issue.project_id,
            id__in=list(scored),
        ).values_list("id", flat=True)
    }
    ordered = [entity for entity in sorted(scored, key=lambda key: -scored[key][0]) if entity in accessible][
        :NEIGHBOUR_LIMIT
    ]
    issues = {
        str(candidate.id): candidate
        for candidate in Issue.objects.filter(id__in=ordered).select_related("project")
    }
    neighbours = []
    for entity in ordered:
        candidate = issues.get(entity)
        if candidate is None:
            continue
        score, snippet = scored[entity]
        neighbours.append(
            Neighbour(
                issue_id=entity,
                identifier=copilot_search._issue_identifier(candidate) or "",
                name=candidate.name or "",
                score=max(0.0, min(1.0, score)),
                snippet=snippet,
                matched="meaning",
            )
        )
    return neighbours


def _text_neighbours(issue: Issue, *, user=None, project=None) -> list[Neighbour]:
    """Full-text neighbours, scored by shared wording (the fallback).

    Candidates come from the same full-text search the Copilot uses, so the
    guard sees exactly the items a person's search would; the score is
    :func:`text_similarity` between the new item and each candidate.

    An *intake* item is never returned by that search (``Issue.issue_objects``
    hides triage), yet two submissions arriving in triage are exactly the
    duplicates triage has to catch. So a triage-state subject is also compared
    against the other open intake items of the project, by title.
    """
    user = user if user is not None else issue.created_by
    subject = _issue_text(issue)
    query = " ".join(list(_tokens(issue.name or ""))[:12]) or (issue.name or "")
    if not query.strip():
        return []
    matches: dict = {}
    try:
        matches = copilot_search.full_text_issue_matches(
            user,
            issue.project.workspace.slug if issue.project_id else "",
            query,
            str(issue.project_id) if issue.project_id else None,
        )
    except Exception as exc:  # noqa: BLE001 - a broken search is "nothing found"
        log_exception(exc)

    candidate_ids = list(matches)[: NEIGHBOUR_LIMIT * 4]
    if _is_triage_issue(issue):
        from plane.db.models import StateGroup

        intake_ids = list(
            Issue.objects.filter(
                project_id=issue.project_id,
                state__group=StateGroup.TRIAGE.value,
                deleted_at__isnull=True,
            )
            .exclude(pk=issue.pk)
            .values_list("id", flat=True)[: NEIGHBOUR_LIMIT * 4]
        )
        candidate_ids.extend(str(pk) for pk in intake_ids)

    candidates = [
        candidate
        for candidate in Issue.objects.filter(project_id=issue.project_id, id__in=candidate_ids)
        .select_related("project")
        .distinct()
        if str(candidate.id) != str(issue.id) and candidate.state_id and not candidate.is_draft
    ]
    neighbours = []
    for candidate in candidates:
        score = text_similarity(subject, _issue_text(candidate))
        if score <= 0:
            continue
        neighbours.append(
            Neighbour(
                issue_id=str(candidate.id),
                identifier=copilot_search._issue_identifier(candidate) or "",
                name=candidate.name or "",
                score=min(1.0, score),
                snippet=((matches.get(str(candidate.id)) or {}).get("snippet") or candidate.name or "")[:200],
                matched="text",
            )
        )
    return neighbours


def find_duplicate(
    issue: Issue, *, cutoff: Optional[float] = None, project=None, user=None
) -> tuple[Optional[Neighbour], str]:
    """The best neighbour of ``issue`` that clears the cut-off, or ``None``.

    Returns ``(neighbour, method)`` where ``method`` is ``meaning``, ``text`` or
    ``none`` — so a caller (and a test) can tell which path answered. A
    neighbour *at* the cut-off counts; one below it does not.
    """
    threshold = similarity_cutoff(project if project is not None else issue.project)
    if cutoff is not None:
        threshold = cutoff

    neighbours = _meaning_neighbours(issue, project=project, user=user)
    method = "meaning" if neighbours is not None else "text"
    if neighbours is None:
        neighbours = _text_neighbours(issue, project=project, user=user)

    best = None
    for neighbour in neighbours:
        if best is None or neighbour.score > best.score:
            best = neighbour
    if best is None or best.score < threshold:
        return None, "none"
    return best, method


# ---------------------------------------------------------------------------
# Selections (what a run is shown) and their pills
# ---------------------------------------------------------------------------


def _project_labels(project) -> list[dict]:
    """The project's labels, as ``{id, name}``, so a proposal names them plainly."""
    from plane.db.models import Label

    return [
        {"id": str(label_id), "name": name}
        for label_id, name in Label.objects.filter(project=project, deleted_at__isnull=True).values_list("id", "name")[
            :40
        ]
    ]


def _is_triage_issue(issue) -> bool:
    from plane.db.models import StateGroup

    return issue.state is not None and issue.state.group == StateGroup.TRIAGE.value


def _event_issue(rule, event, *, intake_only: bool):
    """The work item an event names, scoped to the rule's project, or ``None``.

    Uses the plain manager, not ``Issue.issue_objects``: that one deliberately
    hides triage-state items, and an intake item is exactly that. The event was
    already published for an item the actor could write, and the rule's project
    bounds the lookup again, so this does not widen who can see what.
    """
    issue_id = getattr(event, "work_item_id", "") if event is not None else ""
    if not issue_id:
        return None
    queryset = Issue.objects.filter(
        pk=issue_id,
        workspace_id=rule.workspace_id,
    ).select_related("project", "state")
    if rule.project_id is not None:
        queryset = queryset.filter(project_id=rule.project_id)
    issue = queryset.first()
    if issue is None:
        return None
    if intake_only and not _is_triage_issue(issue):
        return None
    return issue


def triage_selection(rule, event=None, *, now=None) -> dict:
    """What the intake-triage run is shown for one newly arrived item.

    Everything here is deterministic: the item, the project's options (labels,
    default assignee, the single open cycle), the fields this project wants
    proposed, and the likely duplicate when one exists above the cut-off.
    """
    issue = _event_issue(rule, event, intake_only=True)
    if issue is None:
        return {
            "kind": "intake_triage",
            "item": None,
            "summary": "Nothing to triage: no new intake item matched this run.",
        }

    from plane.db.models import Cycle, IntakeIssue

    base = {
        "id": str(issue.id),
        "identifier": copilot_search._issue_identifier(issue),
        "name": issue.name or "",
        "description": (issue.description_stripped or "")[:2000],
        "project_id": str(issue.project_id),
    }
    intake = IntakeIssue.objects.filter(issue_id=issue.id, deleted_at__isnull=True).first()
    if intake is not None:
        base["intake_item_id"] = str(intake.id)

    fields = triage_fields(issue.project)
    # The options the project offers. A single default assignee or a single open
    # cycle is one sensible answer; several are a choice a person (or the model,
    # told the list) makes, never a guess made here.
    options: dict = {"labels": _project_labels(issue.project)}
    if "priority" in fields:
        options["priorities"] = ["urgent", "high", "medium", "low", "none"]
    default_assignee = getattr(issue.project, "default_assignee_id", None)
    if default_assignee is not None:
        options["assignee_id"] = str(default_assignee)
    open_cycles = list(
        Cycle.objects.filter(project=issue.project, deleted_at__isnull=True, archived_at__isnull=True)
        .order_by("-start_date")[:2]
        .values("id", "name", "start_date", "end_date")
    )
    active = [
        cycle for cycle in open_cycles if cycle["end_date"] is None or (now or timezone.now()) <= cycle["end_date"]
    ]
    if len(active) == 1:
        options["cycle_id"] = str(active[0]["id"])
        options["cycle_name"] = active[0]["name"]

    duplicate = None
    if "duplicate" in fields:
        neighbour, method = find_duplicate(issue, project=issue.project, user=rule.owner)
        if neighbour is not None:
            duplicate = {**neighbour.to_payload(), "method": method}

    return {
        "kind": "intake_triage",
        "item": base,
        "fields": fields,
        "options": options,
        "duplicate": duplicate,
        "summary": (
            f"Triage {base['identifier'] or base['name']}: "
            + ("likely duplicate of " + duplicate["identifier"] if duplicate else "no likely duplicate")
        )[:512],
    }


def duplicate_guard_selection(rule, event=None, *, now=None) -> dict:
    """What the duplicate-guard run is shown for one newly created item."""
    issue = _event_issue(rule, event, intake_only=False)
    if issue is None:
        return {
            "kind": "duplicate_guard",
            "item": None,
            "summary": "Nothing to check: no newly created work item matched this run.",
        }
    neighbour, method = find_duplicate(issue, project=issue.project, user=rule.owner)
    base = {
        "id": str(issue.id),
        "identifier": copilot_search._issue_identifier(issue),
        "name": issue.name or "",
        "project_id": str(issue.project_id),
    }
    return {
        "kind": "duplicate_guard",
        "item": base,
        "cutoff": similarity_cutoff(issue.project),
        "match": {**neighbour.to_payload(), "method": method} if neighbour is not None else None,
        "summary": (
            f"{base['identifier'] or base['name']} "
            + (f"looks like a duplicate of {neighbour.identifier}" if neighbour else "has no likely duplicate")
        )[:512],
    }


def _duplicate_comment_html(neighbour: Neighbour) -> str:
    from django.utils.html import escape

    label = escape(neighbour.identifier or neighbour.name)
    snippet = escape((neighbour.snippet or "").strip()[:280])
    body = f"<p>Looks like this may duplicate <strong>{label}</strong>"
    if neighbour.name:
        body += f" ({escape(neighbour.name[:160])})"
    body += ". If it does, link or close one of them; if not, ignore this."
    if snippet:
        body += f"</p><p>{snippet}"
    return body + "</p>"


def _triage_pills(rule, selection: dict) -> list[dict]:
    """The intake pills, with nothing destructive and nothing outside the rule."""
    item = selection.get("item") or {}
    if not item.get("project_id"):
        return []
    allowed = set(rule.allowed_tools or [])
    project_id = item["project_id"]
    fields = selection.get("fields") or []
    options = selection.get("options") or {}
    pills: list[dict] = []

    # Only the fields the project makes unambiguous are pill-ed here; a priority
    # or a label that needs judgement is the model's call (and still a proposal).
    updates: dict = {"project_id": project_id, "work_item_id": item["id"]}
    if "assignee" in fields and options.get("assignee_id"):
        updates["assignee_ids"] = [options["assignee_id"]]
    if "labels" in fields and options.get("label_ids"):
        updates["label_ids"] = list(options["label_ids"])
    if len(updates) > 2 and "update_work_item" in allowed:
        pills.append(
            {
                "tool": "update_work_item",
                "arguments": updates,
                "label": f"Apply the suggested fields to {item.get('identifier') or item.get('name')}",
            }
        )

    duplicate = selection.get("duplicate") or {}
    can_mark = "duplicate" in fields and "mark_intake_duplicate" in allowed
    if can_mark and duplicate.get("id") and item.get("intake_item_id"):
        pills.append(
            {
                "tool": "mark_intake_duplicate",
                "arguments": {
                    "project_id": project_id,
                    "intake_item_id": item["intake_item_id"],
                    "duplicate_of": duplicate["id"],
                },
                "label": f"Mark as a duplicate of {duplicate.get('identifier') or duplicate.get('name')}",
            }
        )
    return pills


def _duplicate_guard_pills(rule, selection: dict) -> list[dict]:
    item = selection.get("item") or {}
    match = selection.get("match") or {}
    allowed = set(rule.allowed_tools or [])
    if not item.get("id") or not match.get("identifier") or not match.get("id"):
        return []
    if "add_work_item_comment" not in allowed:
        return []
    try:
        candidate = Issue.objects.filter(pk=match["id"]).first()
    except Exception:  # noqa: BLE001 - a malformed id is simply not a duplicate
        candidate = None
    if candidate is None:
        return []
    neighbour = Neighbour(
        issue_id=match["id"],
        identifier=match["identifier"],
        name=match.get("name") or "",
        score=float(match.get("score") or 0.0),
        snippet=match.get("snippet") or "",
        matched=match.get("matched") or "meaning",
    )
    created = Issue.objects.filter(pk=item["id"]).first()
    # Someone already said the pair are related (on either side): saying it again
    # is noise, whatever rule, owner or run did it.
    own_identifier = item.get("identifier") or ""
    if created is not None and _mentions(created, [neighbour.identifier]):
        return []
    if _mentions(candidate, [own_identifier]):
        return []
    return [
        {
            "tool": "add_work_item_comment",
            "arguments": {
                "project_id": item["project_id"],
                "work_item_id": item["id"],
                "comment_html": _duplicate_comment_html(neighbour),
            },
            "label": f"Comment that this looks like {neighbour.identifier}",
        }
    ]


def selection_pills(rule, selection: Optional[dict]) -> list[dict]:
    """The deterministic pills a triage or guard selection justifies.

    Each pill is ``{"tool", "arguments", "label"}``; the runner turns them into
    normal ``CopilotProposal`` values from this run, so a person still approves
    each one and the write is carried out as the approver.
    """
    if not isinstance(selection, dict):
        return []
    kind = selection.get("kind")
    if kind == "intake_triage":
        return _triage_pills(rule, selection)
    if kind == "duplicate_guard":
        return _duplicate_guard_pills(rule, selection)
    return []
