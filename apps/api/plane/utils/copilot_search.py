# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Hybrid search for the Copilot (and, optionally, Plane's global search).

Two engines, fused:

* **Full-text** — Postgres ``tsvector`` over a work item's title and plain-text
  description (``Issue.search_vector``) plus its comments
  (``IssueComment.comment_search_vector``), queried with ``SearchQuery``/``SearchRank``
  and indexed by GIN. This runs whether or not "search by meaning" is on, so a
  query matches words that only appear in a description or comment — the thing a
  plain ``icontains`` on the title never found.

* **Vector** — when "search by meaning" is on for a workspace, the query is
  embedded and compared by cosine distance against stored ``CopilotEmbedding``
  rows, so wording that *means* the same thing still matches.

The two ranked lists are combined with reciprocal rank fusion (RRF): an entity's
score is the sum of ``1 / (k + rank)`` across every list it appears in. Results
carry a ``snippet`` and a ``matched`` list (``title``, ``description``,
``comment``, ``meaning``) so the model can say *why* something matched.

Every path is scoped to the projects the caller can see, exactly as the rest of
the registry — no cross-project leakage. The vector leg degrades silently to
full-text when no model is configured or the switch is off.
"""

from __future__ import annotations

import math
from typing import Optional

from django.contrib.postgres.search import SearchHeadline, SearchQuery, SearchRank
from django.db.models import F, Q, Value
from django.db.models.fields import TextField
from django.db.models.functions import Coalesce

from plane.utils import copilot_embedding
from plane.utils.copilot_project_settings import exclude_out_of_meaning_search

# How many results a single hybrid search returns before the caller pages.
SEARCH_LIMIT = 25

# The RRF constant: a high-ish k keeps two engines' top items close together
# rather than letting one list dominate.
_RRF_K = 60


def _guest_scope(user):
    """The guest visibility clause of a work-item access filter."""
    from plane.app.permissions import ROLE

    return (
        Q(project__project_projectmember__role__gt=ROLE.GUEST.value)
        | Q(project__guest_view_all_features=True)
        | Q(created_by=user)
    )


def _issue_access(user, slug: str) -> Q:
    """The work-item access rules, mirroring ``GlobalSearchEndpoint.filter_issues``."""
    return (
        Q(project__project_projectmember__member=user)
        & Q(project__project_projectmember__is_active=True)
        & Q(project__project_projectmember__deleted_at__isnull=True)
        & Q(project__archived_at__isnull=True)
        & Q(workspace__slug=slug)
        & _guest_scope(user)
    )


def _comment_access(user, slug: str) -> Q:
    """Access rules for a work item's comments, mirroring ``_issue_access``.

    Use of ``issue__`` is only the guest "created it" clause; the comment's own
    ``project`` membership mirrors the project membership clauses.
    """
    from plane.app.permissions import ROLE

    return (
        Q(project__project_projectmember__member=user)
        & Q(project__project_projectmember__is_active=True)
        & Q(project__project_projectmember__deleted_at__isnull=True)
        & Q(project__archived_at__isnull=True)
        & Q(workspace__slug=slug)
        & (
            Q(project__project_projectmember__role__gt=ROLE.GUEST.value)
            | Q(project__guest_view_all_features=True)
            | Q(issue__created_by=user)
        )
    )


def _accessible_issue_ids(user, slug: str, project_id: Optional[str] = None) -> set:
    from plane.db.models import Issue

    qs = Issue.issue_objects.filter(_issue_access(user, slug))
    if project_id:
        qs = qs.filter(project_id=project_id)
    return set(map(str, qs.values_list("id", flat=True)))


def _accessible_project_ids(user, slug: str) -> set:
    from plane.db.models import Issue

    return set(
        map(
            str,
            Issue.issue_objects.filter(_issue_access(user, slug)).values_list("project_id", flat=True).distinct(),
        )
    )


def _query_obj(query: str) -> SearchQuery:
    # websearch lets a human quote a phrase or "-exclude" a term; it still
    # behaves like plain keyword search for a single word.
    return SearchQuery(query, config="english", search_type="websearch")


def _cosine(a, b) -> float:
    if not a or not b or len(a) != len(b):
        # Empty or mismatched-width vectors must not be compared.
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _name_contains(name: str, query: str) -> bool:
    """A cheap title-match signal for the ``matched`` metadata (not the ranking)."""
    return bool(name) and query.strip().lower() in name.lower()


def _issue_identifier(issue) -> Optional[str]:
    if issue is None or issue.project_id is None:
        return None
    try:
        return f"{issue.project.identifier}-{issue.sequence_id}"
    except Exception:  # noqa: BLE001 - identifier is cosmetic
        return None


def full_text_issue_matches(user, slug: str, query: str, project_id: Optional[str] = None) -> dict:
    """Ranked work items whose title, description or comments match ``query``.

    Returns a dict keyed by ``str(issue.id)`` → ``{"rank", "matched", "snippet"}``.
    A work item whose *comment* matches is mapped back to its parent item.
    """
    from plane.db.models import Issue, IssueComment

    query_obj = _query_obj(query)

    base = (
        Issue.issue_objects.filter(_issue_access(user, slug), search_vector=query_obj)
        .annotate(
            rank=SearchRank(F("search_vector"), query_obj),
            headline=SearchHeadline(
                Coalesce("description_stripped", Value("", output_field=TextField())),
                query_obj,
                config="english",
            ),
        )
        .select_related("project")
    )
    if project_id:
        base = base.filter(project_id=project_id)

    matches: dict = {}
    for issue in base:
        headline = issue.headline or ""
        matched = []
        if _name_contains(issue.name, query):
            matched.append("title")
        if headline:
            matched.append("description")
        matches[str(issue.id)] = {
            "rank": float(issue.rank),
            "matched": matched or ["title"],
            "snippet": headline or issue.name[:200],
        }

    # Comment matches: a term that lives only in a comment maps to its parent.
    comments = (
        IssueComment.objects.filter(
            _comment_access(user, slug),
            comment_search_vector=query_obj,
        )
        .annotate(rank=SearchRank(F("comment_search_vector"), query_obj))
        .select_related("issue", "issue__project")
    )
    if project_id:
        comments = comments.filter(project_id=project_id)

    for comment in comments:
        issue = comment.issue
        entry = matches.setdefault(
            str(issue.id),
            {"rank": 0.0, "matched": [], "snippet": (comment.comment_stripped or "")[:200]},
        )
        entry["rank"] += float(comment.rank)
        if "comment" not in entry["matched"]:
            entry["matched"].append("comment")

    return matches


def vector_issue_matches(
    user,
    slug: str,
    query: str,
    workspace,
    project_id: Optional[str] = None,
) -> dict:
    """Ranked work items by vector similarity, keyed by ``str(issue.id)``.

    The embedder is the single injectable seam (``copilot_embedding.embed``), so a
    test can supply a fake model without a live sidecar.
    """
    from plane.db.models import CopilotEmbedding, EmbeddingModel

    if not copilot_embedding.search_by_meaning_enabled(workspace):
        return {}

    model = EmbeddingModel.objects.filter(status=EmbeddingModel.STATUS_READY).first()
    if model is None:
        return {}

    try:
        query_vector = copilot_embedding.embed(model, [query])[0]
    except Exception:  # noqa: BLE001 - a broken model falls back to full-text only
        return {}

    rows = CopilotEmbedding.objects.filter(
        workspace__slug=slug,
        entity_type=CopilotEmbedding.ENTITY_WORK_ITEM,
        model_key=model.name,
        deleted_at__isnull=True,
    )
    if project_id:
        rows = rows.filter(project_id=project_id)
    # A project admin may leave their project out of search by meaning.
    rows = exclude_out_of_meaning_search(rows)

    accessible = _accessible_issue_ids(user, slug, project_id)

    scored: dict = {}
    for row in rows:
        issue_id = str(row.entity_id)
        if issue_id not in accessible:
            continue
        score = _cosine(query_vector, row.embedding or [])
        if score <= 0:
            continue
        best = scored.get(issue_id)
        if best is None or score > best["score"]:
            scored[issue_id] = {
                "score": score,
                "matched": ["meaning"],
                "snippet": (row.chunk_text or "")[:200],
            }

    return scored


def _rrf(*lists, k: int = _RRF_K) -> list:
    """Reciprocal-rank-fuse several id-ranked lists into one, best first."""
    scores: dict = {}
    for ranked in lists:
        for rank, item in enumerate(ranked):
            if not item:
                continue
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank + 1)
    return [item for item, _ in sorted(scores.items(), key=lambda kv: -kv[1])]


def hybrid_issue_search(
    user,
    slug: str,
    query: str,
    workspace,
    project_id: Optional[str] = None,
    limit: int = SEARCH_LIMIT,
) -> dict:
    """Fuse full-text and vector matches into one ranked list of work items."""
    from plane.db.models import Issue

    text = full_text_issue_matches(user, slug, query, project_id)
    vector = vector_issue_matches(user, slug, query, workspace, project_id)

    text_order = sorted(text, key=lambda i: -text[i]["rank"])
    vector_order = sorted(vector, key=lambda i: -vector[i]["score"])
    fused = _rrf(text_order, vector_order)

    issues = {
        str(i.id): i for i in Issue.issue_objects.filter(id__in=[i for i in fused]).select_related("project", "state")
    }

    results = []
    for issue_id in fused:
        if len(results) >= limit:
            break
        entry_text = text.get(issue_id)
        entry_vector = vector.get(issue_id)
        issue = issues.get(issue_id)
        if issue is None and entry_text is None and entry_vector is None:
            continue

        matched = []
        if entry_text:
            matched.extend(entry_text["matched"])
        if entry_vector:
            matched.extend(entry_vector["matched"])

        # De-duplicate while preserving order.
        seen: set = set()
        matched = [m for m in matched if not (m in seen or seen.add(m))]

        snippet = ""
        if entry_vector and entry_vector.get("snippet"):
            snippet = entry_vector["snippet"]
        elif entry_text and entry_text.get("snippet"):
            snippet = entry_text["snippet"]

        row = {
            "id": issue_id,
            "name": issue.name if issue else "",
            "matched": matched or ["title"],
        }
        if issue is not None:
            row["priority"] = issue.priority
            if issue.state_id:
                row["state"] = issue.state.name
        identifier = _issue_identifier(issue)
        if identifier:
            row["identifier"] = identifier
        if snippet:
            row["snippet"] = snippet
        results.append(row)

    return {"query": query, "results": results, "count": len(results)}


def find_similar(user, slug: str, entity_type: str, entity_id: str, project_id: Optional[str] = None) -> dict:
    """Duplicate-detection groundwork: the entities most similar to ``entity_id``."""
    from plane.db.models import CopilotEmbedding, EmbeddingModel, Issue

    if entity_type != CopilotEmbedding.ENTITY_WORK_ITEM:
        return {"error": "find_similar supports work_item for now"}

    workspace = _workspace(slug)
    if not copilot_embedding.search_by_meaning_enabled(workspace):
        return {"error": "Search by meaning is off; similarity is unavailable"}

    issue = Issue.issue_objects.filter(_issue_access(user, slug), id=entity_id).select_related("project").first()
    if issue is None:
        return {"error": "Work item not found or access denied"}

    model = EmbeddingModel.objects.filter(status=EmbeddingModel.STATUS_READY).first()
    if model is None:
        return {"error": "No embedding model is ready"}

    text = f"{issue.name}\n{issue.description_stripped or ''}".strip()
    try:
        query_vector = copilot_embedding.embed(model, [text])[0]
    except Exception:  # noqa: BLE001
        return {"error": "Could not embed the work item"}

    rows = CopilotEmbedding.objects.filter(
        workspace__slug=slug,
        entity_type=CopilotEmbedding.ENTITY_WORK_ITEM,
        model_key=model.name,
        deleted_at__isnull=True,
    ).exclude(entity_id=entity_id)
    # A project admin may leave their project out of search by meaning.
    rows = exclude_out_of_meaning_search(rows)
    if project_id:
        rows = rows.filter(project_id=project_id)
    else:
        rows = rows.filter(project_id__in=_accessible_project_ids(user, slug))

    scored = {}
    for row in rows:
        score = _cosine(query_vector, row.embedding or [])
        if score <= 0:
            continue
        best = scored.get(str(row.entity_id))
        if best is None or score > best["score"]:
            scored[str(row.entity_id)] = {"score": score, "snippet": (row.chunk_text or "")[:200]}

    accessible = _accessible_issue_ids(user, slug, project_id)
    order = [i for i in sorted(scored, key=lambda i: -scored[i]["score"]) if i in accessible][:SEARCH_LIMIT]
    issues = {str(i.id): i for i in Issue.issue_objects.filter(id__in=[i for i in order]).select_related("project")}

    return {
        "entity": entity_type,
        "id": entity_id,
        "similar": [
            {
                "id": iid,
                "name": issues[iid].name if iid in issues else None,
                "identifier": _issue_identifier(issues.get(iid)),
                "score": round(scored[iid]["score"], 4),
                "snippet": scored[iid]["snippet"],
                "matched": ["meaning"],
            }
            for iid in order
        ],
    }


def _workspace(slug: str):
    from plane.db.models import Workspace

    return Workspace.objects.filter(slug=slug).first()


def search_work_items(
    user,
    slug: str,
    query: str,
    workspace=None,
    project_id: Optional[str] = None,
    limit: int = SEARCH_LIMIT,
) -> dict:
    """The work-item search used by both the Copilot's ``search`` and
    ``search_work_items`` tools.

    Fuses full-text and vector results (``hybrid_issue_search``), then appends a
    title-substring catch-all for rows whose tsvector is NULL (e.g. bulk-created)
    or whose tokenisation full-text would reject, so recall never drops below the
    old ``icontains`` behaviour.
    """
    from plane.db.models import Issue

    if workspace is None:
        workspace = _workspace(slug)

    result = hybrid_issue_search(user, slug, query, workspace, project_id=project_id, limit=limit)
    rows = result["results"]
    seen = {r["id"] for r in rows}

    legacy = Issue.issue_objects.filter(_issue_access(user, slug), name__icontains=query)
    if project_id:
        legacy = legacy.filter(project_id=project_id)

    for issue in legacy.select_related("project", "state").order_by("-updated_at"):
        if len(rows) >= limit:
            break
        iid = str(issue.id)
        if iid in seen:
            continue
        rows.append(
            {
                "id": iid,
                "name": issue.name,
                "identifier": _issue_identifier(issue),
                "priority": issue.priority,
                "state": issue.state.name if issue.state_id else None,
                "matched": ["title"],
            }
        )
        seen.add(iid)

    result["results"] = rows
    result["count"] = len(rows)
    return result
