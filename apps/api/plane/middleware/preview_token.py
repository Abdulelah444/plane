# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The middleware half of an interactive document's read-only API access (plan 2e).

THE BOUNDARY, IN ONE PLACE (the other half is ``plane.utils.preview_token``)
--------------------------------------------------------------------------

A document in its preview frame has an opaque origin, so it sends no session
cookie and a naive ``fetch`` to the app arrives anonymous. It carries a
short-lived, signed **preview token** instead — bound to ``(user, block id)``,
minted per view, passed to the frame over ``postMessage`` after load, never in a
URL. This middleware is what makes that token read-only, and it decides before
any view runs:

* Allowed: ``GET``/``HEAD`` on a route whose URL name is in
  ``preview_token.READ_ROUTES`` (one explicit route per allowlisted read tool:
  ``read_work_item``, ``list_work_items``, ``aggregate_work_items``,
  ``list_modules``, ``search_pages``). The route's own name is resolved here, so
  a path that merely *looks* like a read does not qualify.
* Refused, with 403 and no view called: every other method; every other route,
  including routes added later (they are not on the list); an expired, forged or
  missing token on a request that presents itself as a preview request.

Authentication is replaced, not added: the token's user is set on the request,
and the request's session is detached for its lifetime, so a preview request can
never act with more than the token's own read scope — whatever cookies the
browser happened to send.

A request that carries no token is untouched: it is an ordinary app request and
goes through the normal session / API-token authentication.
"""

from __future__ import annotations

from django.http import JsonResponse
from django.urls import Resolver404, resolve

from plane.utils import preview_token
from plane.utils.preview_token import PREFIX as TOKEN_PREFIX


class PreviewTokenMiddleware:
    """Refuse a preview token on anything but an allowlisted read route."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        payload = preview_token.read_token(request)
        if payload is None or not payload.startswith(TOKEN_PREFIX):
            return self.get_response(request)
        payload = payload[len(TOKEN_PREFIX) :]

        problem = self._refusal(request, payload)
        if problem is not None:
            return problem

        try:
            user = preview_token.user_from_token(payload)
            scope = preview_token.scope_from_token(payload)
        except preview_token.PreviewTokenError as error:
            return _forbidden(str(error))

        # Act as the token's user, for this request only. The session is what
        # would otherwise authenticate (or not): detaching it is the simplest
        # way to be sure nothing downstream reads a cookie the frame never sent.
        request.preview_token = payload
        request.preview_scope = scope
        request.session = _EmptySession()
        request._force_auth_user = user
        return self.get_response(request)

    def _refusal(self, request, payload):
        if request.method not in preview_token.READ_METHODS:
            return _forbidden(f"A preview can only read: {request.method} is not allowed.")
        try:
            match = resolve(request.path_info)
        except Resolver404:
            return _forbidden("This route is not available to a preview.")
        name = match.url_name
        if name not in preview_token.READ_ROUTES:
            return _forbidden(f"“{name or request.path_info}” is not one of the reads a preview may make.")
        try:
            block = preview_token.token_block_id(payload)
            scope = preview_token.scope_from_token(payload)
        except preview_token.PreviewTokenError as error:
            return _forbidden(str(error))
        # A token is for the document it was minted for, in its own project.
        if not block:
            return _forbidden("This preview token is not bound to a document.")
        if scope["project_id"] and str(match.kwargs.get("project_id")) != scope["project_id"]:
            return _forbidden("This preview token belongs to another project.")
        if scope["slug"] and str(match.kwargs.get("slug")) != scope["slug"]:
            return _forbidden("This preview token belongs to another workspace.")
        return None


class _EmptySession:
    """A session that holds nothing and saves nothing.

    The frame sends no cookie, and a preview request must not adopt one: this
    stands in for ``request.session`` for the life of the request so a view that
    touches it finds an empty session rather than a signed-in one.
    """

    session_key = None
    modified = False
    accessed = False

    def __getitem__(self, key):
        raise KeyError(key)

    def get(self, key, default=None):
        return default

    def setdefault(self, key, default=None):
        return default

    def pop(self, key, default=None):
        return default

    def __contains__(self, key):
        return False

    def __iter__(self):
        return iter(())

    def __len__(self):
        return 0

    def is_empty(self):
        return True

    def flush(self):
        return None

    def set_expiry(self, value):
        return None

    def save(self):
        return None


def _forbidden(message: str) -> JsonResponse:
    return JsonResponse({"error": message, "code": "PREVIEW_TOKEN_REFUSED"}, status=403)
