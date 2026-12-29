# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Relations diagrams are drawn by our code from a table naming other modules."""

import pytest

from plane.utils import template_generation as tg
from plane.utils.template_blocks import render_blocks


def _blocks():
    return [
        {"type": "table", "columns": [{"key": "from"}, {"key": "what"}]},
        {
            "type": "relations",
            "source_block": 0,
            "needs_column": "from",
            "gives_column": "to",
            "what_column": "what",
            "self": "Tenancy",
        },
    ]


@pytest.mark.unit
class TestRelationsFromRows:
    def test_a_row_naming_a_module_becomes_an_incoming_edge(self):
        data = {"0": {"rows": [{"from": "Accounts", "what": "the person's name"}]}}
        out = tg._attach_relations(_blocks(), data)

        relations = out["1"]
        assert relations["kind"] == "relations"
        assert [node["label"] for node in relations["nodes"]] == ["Tenancy", "Accounts"]
        assert relations["edges"] == [{"from": "Accounts", "to": "Tenancy", "label": "the person's name"}]

    def test_the_module_itself_is_always_a_node(self):
        out = tg._attach_relations(_blocks(), {"0": {"rows": []}})
        assert out["1"]["nodes"] == [{"id": "Tenancy", "label": "Tenancy"}]
        assert out["1"]["edges"] == []

    def test_repeated_modules_are_one_node(self):
        data = {
            "0": {
                "rows": [
                    {"from": "Notifications", "what": "an email"},
                    {"from": "Notifications", "what": "a digest"},
                ]
            }
        }
        out = tg._attach_relations(_blocks(), data)
        assert [node["label"] for node in out["1"]["nodes"]] == ["Tenancy", "Notifications"]
        assert len(out["1"]["edges"]) == 2

    def test_edges_never_point_a_module_at_itself(self):
        data = {"0": {"rows": [{"from": "Tenancy", "what": "itself"}]}}
        out = tg._attach_relations(_blocks(), data)
        assert out["1"]["edges"] == []
        assert [node["label"] for node in out["1"]["nodes"]] == ["Tenancy"]

    def test_a_missing_source_block_yields_only_the_self_node(self):
        out = tg._attach_relations(_blocks(), {})
        assert len(out["1"]["nodes"]) == 1
        assert out["1"]["edges"] == []

    def test_falls_back_to_a_neutral_self_label(self):
        blocks = [{**entry} for entry in _blocks()]
        blocks[1].pop("self")
        out = tg._attach_relations(blocks, {"0": {"rows": [{"from": "Billing"}]}})
        assert out["1"]["nodes"][0]["label"] == "This module"

    def test_the_diagram_renders_as_a_readable_list(self):
        data = {"0": {"rows": [{"from": "Accounts", "what": "names"}]}}
        out = tg._attach_relations(_blocks(), data)
        # The renderer is keyed by block index, so the diagram is payload "0".
        html = render_blocks([{"type": "relations"}], {"0": out["1"]})

        assert "Accounts" in html
        assert "Tenancy" in html

    def test_without_a_source_block_every_table_above_is_read(self):
        # The starter's shape: a "needs" table and a "gives" table, then the
        # diagram. With no source_block, both tables feed the diagram.
        blocks = [
            {"type": "table", "columns": [{"key": "from"}, {"key": "what"}]},
            {"type": "table", "columns": [{"key": "to"}, {"key": "what"}]},
            {
                "type": "relations",
                "needs_column": "from",
                "gives_column": "to",
                "what_column": "what",
                "self": "Tenancy",
            },
        ]
        data = {
            "0": {"rows": [{"from": "Accounts", "what": "names"}]},
            "1": {"rows": [{"to": "Billing", "what": "invoices"}]},
        }
        out = tg._attach_relations(blocks, data)

        relations = out["2"]
        labels = [node["label"] for node in relations["nodes"]]
        assert "Accounts" in labels
        assert "Billing" in labels
        assert ("Accounts", "Tenancy") in {(edge["from"], edge["to"]) for edge in relations["edges"]}
        assert ("Tenancy", "Billing") in {(edge["from"], edge["to"]) for edge in relations["edges"]}
