# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Read-only API access for an interactive document in its preview (plan 2e).

WHERE THE BOUNDARY IS, AND WHY IT IS NOT PROMISED BY THE DOCUMENT
===============================================================

An interactive document is shown in a frame with an opaque origin
(``allow-scripts``, never ``allow-same-origin``). That is what keeps it away from
the app's cookies, storage and DOM — and it is also why a plain ``fetch`` from
inside it arrives anonymous: the browser sends no session cookie, so the app
would answer 401. The document therefore gets a credential of its own.

The boundary is enforced on **our** side, twice, and never by asking the
document to behave:

* **The middleware refuses first.** :func:`plane.middleware.preview_token` sees
  every request that carries a preview token. It accepts the token only for
  ``GET``/``HEAD`` on a route whose URL name is in :data:`READ_API` — an explicit
  allowlist, one route per read tool. Any other method, and any route not named
  there, is refused with 403 *before* authentication or a view runs. So a route
  added tomorrow cannot be reached by a document by accident; reaching it takes
  an edit to this file. Deliberately not "any GET": a GET can still write
  (archive, mark-read) and can still return what the reader may not see.
* **The browser refuses second.** The preview response's CSP has
  ``default-src 'none'``, so ``connect-src`` has to be granted per block: it
  names the app's origin only when the block sets ``allow_api``
  (:func:`plane.utils.vault_preview.preview_csp`). A block that did not ask for
  the API cannot make a network request at all, even with a token in hand.

WHAT THE TOKEN IS
=================

A short-lived, signed statement — minutes, not a session — bound to
``(user, block id)``, carrying the one workspace and project the document was
made for and the workspace it was made in. It is a *credential*, so it is never
put in a URL (a preview URL ends up in ``Referer`` headers, history and access
logs): the app mints it per view and hands it to the frame over ``postMessage``
after the document has loaded (:func:`mint_preview_token`, the
``project-vault-file-document``/``template-visual-token`` endpoints).

The token carries the user's **own** visibility, because it acts as that user:
:func:`user_from_token` returns the same ``User`` row, and every allowlisted
route resolves what to return through that user's membership — exactly as if
they had signed in. A document can therefore never see more than the person
looking at it, and it never has a write path.
"""

from __future__ import annotations

import uuid
from typing import Optional

from django.core import signing
from django.utils import timezone

#: How long one preview token is good for. A view mints a fresh one every time
#: it opens a document; this only bounds a misused copy.
TOKEN_TTL_SECONDS = 5 * 60

#: The signing salt: a token is only good for this purpose.
SALT = "plane.preview-token.v1"

#: The prefix a preview token carries, so the middleware can recognise one
#: before parsing it (an ordinary API key never starts with it).
PREFIX = "preview."

#: The methods a preview token may carry. Anything else (POST, PUT, PATCH,
#: DELETE) is refused by the middleware, whatever the route allows.
READ_METHODS = frozenset({"GET", "HEAD"})

#: The read tools an interactive document may reach, and the one route each is
#: served by (``plane.app.urls`` URL names). This is the whole allowlist: a
#: route absent from it is refused, and a route named with a method outside
#: :data:`READ_METHODS` is refused. It starts with the five read tools plan 2e
#: names, which is what a dashboard needs — one work item, a list, a count, a
#: project's modules and a search over its pages.
READ_API: dict[str, str] = {
    # read_work_item — one work item in full (its detail route).
    "read_work_item": "project-issue-detail",
    # list_work_items — the project's work items, filterable.
    "list_work_items": "project-issue",
    # aggregate_work_items — counts and estimate sums over the same set.
    "aggregate_work_items": "copilot-preview-work-items-aggregate",
    # list_modules — the project's modules.
    "list_modules": "project-modules",
    # search_pages — the project's pages, searched by name.
    "search_pages": "project-pages",
}

#: Every route a preview token may reach, for the middleware's lookup.
READ_ROUTES = frozenset(READ_API.values())


class PreviewTokenError(ValueError):
    """A preview token that is absent, malformed, expired or wrongly scoped."""


def mint_preview_token(*, user, block_id: str, slug: str, project_id=None) -> dict:
    """A fresh read-only token for one viewer of one block.

    ``block_id`` is the document's block id (``blk-…``); the token is bound to
    it so a stolen copy is useless for any other document. Returns the payload
    the app passes to the frame: the token, when it expires and what it allows —
    the frame needs no other knowledge of the rules.
    """
    if user is None or not getattr(user, "pk", None):
        raise PreviewTokenError("A preview token needs the viewer it acts as.")
    block = str(block_id or "").strip()
    if not block:
        raise PreviewTokenError("A preview token needs the block it belongs to.")
    storey = {
        "v": 1,
        "u": str(user.pk),
        "b": block,
        "w": str(getattr(user, "last_workspace_id", None) or ""),
        "s": str(slug or ""),
        "p": str(project_id) if project_id else "",
    }
    token = signing.dumps(storey, salt=SALT)
    return {
        # The `preview.` prefix is what tells the middleware this bearer token is
        # a preview token (see plane.middleware.preview_token) and not an API key.
        "token": f"Bearer {PREFIX}{token}",
        "expires_at": (timezone.now() + timezone.timedelta(seconds=TOKEN_TTL_SECONDS)).isoformat(),
        "ttl": TOKEN_TTL_SECONDS,
        # What the frame may do with it: the tools, and that they are reads.
        "tools": sorted(READ_API),
        "methods": sorted(READ_METHODS),
    }


def _parse(payload: str) -> dict:
    try:
        storey = signing.loads(payload, salt=SALT, max_age=TOKEN_TTL_SECONDS)
    except signing.SignatureExpired as error:
        raise PreviewTokenError("This preview token has expired; reopen the document.") from error
    except signing.BadSignature as error:
        raise PreviewTokenError("This preview token is not valid.") from error
    if not isinstance(storey, dict) or storey.get("v") != 1:
        raise PreviewTokenError("This preview token is not valid.")
    return storey


def read_token(request) -> Optional[str]:
    """The token a request carries, from ``Authorization`` only.

    Never from a query string or a cookie: a credential in a URL is written down
    by every proxy on the way, and a cookie is exactly what the frame cannot
    send. ``None`` when the request carries none (an ordinary session request).
    """
    header = (request.META.get("HTTP_AUTHORIZATION") or "").strip()
    if not header:
        return None
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        return None
    return value.strip()


def token_block_id(payload: str) -> str:
    """The block a token is bound to (its routing scope)."""
    return str(_parse(payload).get("b") or "")


def user_from_token(payload: str):
    """The user a token acts as, or raise :class:`PreviewTokenError`.

    Returns the same ``User`` row the token was minted for, so a view resolves
    visibility through that person's own membership.
    """
    from plane.db.models import User

    storey = _parse(payload)
    try:
        user_id = uuid.UUID(str(storey.get("u")))
    except (TypeError, ValueError) as error:
        raise PreviewTokenError("This preview token is not valid.") from error
    user = User.objects.filter(pk=user_id, is_active=True).first()
    if user is None:
        raise PreviewTokenError("The person this document was opened for no longer exists.")
    return user


def scope_from_token(payload: str) -> dict:
    """Where a token may read: ``{workspace_id, slug, project_id}``.

    ``workspace_id`` is the viewer's active workspace (their session's
    ``last_workspace_id`` at mint time), so the view resolver can bind the
    workspace the same way the session middleware does; ``slug`` and
    ``project_id`` pin the document's own project. Empty strings when unset.
    """
    storey = _parse(payload)
    return {
        "workspace_id": str(storey.get("w") or ""),
        "slug": str(storey.get("s") or ""),
        "project_id": str(storey.get("p") or ""),
    }
