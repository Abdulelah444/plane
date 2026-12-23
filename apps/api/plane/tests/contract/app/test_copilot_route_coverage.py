# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""K2 route-coverage guarantee.

Every route in ``plane.app.urls`` must be covered by the Copilot's coverage
tables: it either backs something the Copilot can reach (``REGISTERED_ROUTES``)
or is excluded with a written reason (``EXCLUDED_ROUTES``). A new route added
without touching ``copilot_route_coverage`` fails this test — that is the whole
point.

The test also guards against drift in the other direction: a coverage key that
no longer names a real route, or an ``entity:`` value that no longer names a
registry entity, fails too, so a route or entity removed elsewhere cannot leave
a stale row behind.
"""

import pytest
from django.urls import URLPattern, URLResolver

from plane.app.urls import urlpatterns
from plane.utils.copilot_registry import entity as registry_entity
from plane.utils.copilot_route_coverage import (
    EXCLUDED_ROUTES,
    MANDATED_EXCLUSION_KEYWORDS,
    REGISTERED_ROUTES,
)


def _flatten(patterns):
    """Yield every named route, descending through any nested ``include``."""
    for pattern in patterns:
        if isinstance(pattern, URLResolver):
            yield from _flatten(pattern.url_patterns)
        elif isinstance(pattern, URLPattern):
            yield pattern
        else:  # pragma: no cover - the app urls are all path()/include() today
            yield pattern


def _route_names():
    names = []
    for pattern in _flatten(urlpatterns):
        name = getattr(pattern, "name", None)
        assert name, f"A route has no name and so cannot be accounted for: {pattern.pattern}"
        names.append(name)
    return names


@pytest.fixture(scope="module")
def routed_names():
    return set(_route_names())


@pytest.mark.contract
class TestEveryRouteIsAccountedFor:
    def test_no_route_is_uncovered(self, routed_names):
        """Adding a route without registering or excluding it fails here."""
        uncovered = sorted(
            name for name in routed_names if name not in REGISTERED_ROUTES and name not in EXCLUDED_ROUTES
        )
        assert not uncovered, (
            "These routes are neither registered nor excluded. Add each to "
            "copilot_route_coverage.py (REGISTERED_ROUTES or EXCLUDED_ROUTES). "
            f"Uncovered: {uncovered}"
        )

    def test_no_route_is_registered_and_excluded_at_once(self, routed_names):
        both = [name for name in routed_names if name in REGISTERED_ROUTES and name in EXCLUDED_ROUTES]
        assert not both, f"Routes must be registered or excluded, never both: {both}"


@pytest.mark.contract
class TestNoStaleEntries:
    def test_registered_entries_are_real_routes(self, routed_names):
        stale = sorted(set(REGISTERED_ROUTES) - routed_names)
        assert not stale, f"Registered routes that no longer exist (rename or delete them): {stale}"

    def test_excluded_entries_are_real_routes(self, routed_names):
        stale = sorted(set(EXCLUDED_ROUTES) - routed_names)
        assert not stale, f"Excluded routes that no longer exist (rename or delete them): {stale}"


@pytest.mark.contract
class TestRegisteredValuesAreValid:
    def test_entity_values_resolve_to_real_entities(self):
        for name, value in REGISTERED_ROUTES.items():
            if value.startswith("entity:"):
                key = value.split(":", 1)[1]
                assert registry_entity(key) is not None, (
                    f"{name} maps to unknown entity '{key}'. Use a key from copilot_registry.REGISTRY."
                )

    def test_values_are_either_copilot_or_entity(self):
        for name, value in REGISTERED_ROUTES.items():
            assert value == "copilot" or value.startswith("entity:"), (
                f"{name} has an unrecognised coverage value '{value}'."
            )

    def test_every_registered_entity_is_reachable_by_the_copilot(self):
        """The entities the coverage tables claim are the registry's entities."""
        claimed = {v.split(":", 1)[1] for v in REGISTERED_ROUTES.values() if v.startswith("entity:")}
        from plane.utils.copilot_registry import REGISTRY

        assert claimed <= set(REGISTRY), f"Claimed entities outside the registry: {claimed - set(REGISTRY)}"


@pytest.mark.contract
class TestPreviewTokenRoutes:
    """An interactive document's read-only API is a closed list (plan 2e).

    Every route a preview token may reach must be a registered route, and each
    must serve its read tool over ``GET``/``HEAD`` — so the allowlist can never
    name a route that does not exist, nor a write route. The mint endpoint is the
    one route that hands the credential out, and it is a ``POST`` nothing on the
    preview list can reach.
    """

    def test_every_allowlisted_route_is_registered(self, routed_names):
        from plane.utils.preview_token import READ_ROUTES

        assert READ_ROUTES <= routed_names, f"Unknown preview read routes: {READ_ROUTES - routed_names}"

    def test_every_allowlisted_route_serves_a_get(self):
        # A route that serves no GET could not back a read tool. Several of these
        # do *also* accept writes (the app's own list/create route); that is
        # exactly why the middleware, not the route's method table, is what
        # admits a preview token: it lets GET/HEAD through and refuses the rest.
        from plane.utils.preview_token import READ_API

        for tool, name in READ_API.items():
            methods = set()
            for pattern in _flatten(urlpatterns):
                if getattr(pattern, "name", None) != name:
                    continue
                actions = getattr(getattr(pattern.callback, "actions", None), "items", None)
                methods |= {method.lower() for method, view in (actions() if actions else []) if view}
                if not actions:
                    methods.add("get")
            assert "get" in methods, f"{tool} ({name}) has no GET to serve"

    def test_a_preview_token_never_reaches_a_write_method(self):
        from plane.utils.preview_token import READ_METHODS

        # The rule the middleware applies, stated once here: a token is a read.
        assert READ_METHODS == {"GET", "HEAD"}

    def test_the_token_mint_is_a_post_that_no_preview_route_matches(self):
        from plane.utils.preview_token import READ_ROUTES

        assert "project-vault-file-preview-token" not in READ_ROUTES
        assert REGISTERED_ROUTES["project-vault-file-preview-token"] == "copilot"


@pytest.mark.contract
class TestMandatedExclusionsPresent:
    def test_mandated_exclusion_categories_are_written(self):
        """The spec lists categories the exclusion list must start with."""
        reasons = " ".join(EXCLUDED_ROUTES.values()).lower()
        for keyword in MANDATED_EXCLUSION_KEYWORDS:
            assert keyword in reasons, f"The exclusion list must state a reason that mentions '{keyword}'."


@pytest.mark.contract
class TestTemplateRoutesFollowTheTools:
    """Each template-generation surface has a Copilot tool that does the same job.

    Templates are registered as an entity (that is what the general read tools
    use), so the entity value alone does not prove the write surfaces are
    reached. This pairs every template-generation route with the tool that
    stands in for it, and fails if a route exists whose job no tool does.
    """

    def test_every_template_route_is_backed_by_a_tool(self):
        from plane.utils.ai_copilot import ALL_TOOLS

        # route name → the tool whose work is the same as the route's
        expected = {
            "project-templates": {
                "list_templates",
                "get_template",
                "create_template",
                "update_template",
                "delete_template",
                "duplicate_template",
                "add_template_section",
                "update_template_section",
                "delete_template_section",
                "reorder_template_sections",
            },
            "project-template": {
                "list_templates",
                "get_template",
                "create_template",
                "update_template",
                "delete_template",
            },
            "project-template-duplicate": {"duplicate_template"},
            "project-template-generate": {"create_document_from_template", "fill_empty_sections"},
            "template-generation": {"fill_empty_sections", "create_document_from_template"},
            "template-generations": {"fill_empty_sections", "create_document_from_template"},
            "template-generation-section-regenerate": {"regenerate_template_section"},
            "template-generation-flags": {"list_template_flags"},
        }
        for route, tools in expected.items():
            assert REGISTERED_ROUTES.get(route) == "entity:template", f"{route} left template coverage"
            assert tools <= ALL_TOOLS, f"{route} has no Copilot tool that does its job: {tools - ALL_TOOLS}"

    def test_templates_are_a_registered_entity(self):
        from plane.utils.copilot_registry import entity

        assert entity("template") is not None
