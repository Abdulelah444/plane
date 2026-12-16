/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
// local imports
import { layoutNodes, relationsFromTable } from "../data-block/relations";

describe("relations: built from a needs/gives table", () => {
  it("turns each named module into a node and each row into a directed edge", () => {
    const data = relationsFromTable({
      self: "Tenancy",
      needs: [{ to: "Accounts", what: "the person's name" }],
      gives: [{ to: "Notifications", what: "who to invite" }],
    });

    expect(data.nodes.map((node) => node.label)).toEqual(["Tenancy", "Accounts", "Notifications"]);
    // A need points into the module; a give points out of it.
    expect(data.edges).toEqual([
      { from: "Accounts", to: "Tenancy", label: "the person's name" },
      { from: "Tenancy", to: "Notifications", label: "who to invite" },
    ]);
  });

  it("always includes the described module, even with no links", () => {
    const data = relationsFromTable({ self: "Tenancy", needs: [], gives: [] });
    expect(data.nodes).toEqual([{ id: "Tenancy", label: "Tenancy" }]);
    expect(data.edges).toEqual([]);
  });

  it("collapses a module named twice into one node", () => {
    const data = relationsFromTable({
      self: "Tenancy",
      needs: [
        { to: "Notifications", what: "an email" },
        { to: "Notifications", what: "a digest" },
      ],
      gives: [],
    });
    expect(data.nodes.map((node) => node.label)).toEqual(["Tenancy", "Notifications"]);
    expect(data.edges.length).toBe(2);
  });

  it("ignores blank names and never points a module at itself", () => {
    const data = relationsFromTable({
      self: "Tenancy",
      needs: [{ to: "   " }, { to: "Tenancy" }],
      gives: [{ to: "Tenancy" }],
    });
    expect(data.nodes.map((node) => node.label)).toEqual(["Tenancy"]);
    expect(data.edges).toEqual([]);
  });

  it("labels an edge 'needs' or 'gives' when the table gave no reason", () => {
    const data = relationsFromTable({
      self: "Tenancy",
      needs: [{ to: "Accounts" }],
      gives: [{ to: "Billing" }],
    });
    expect(data.edges.map((edge) => edge.label)).toEqual(["needs", "gives"]);
  });
});

describe("relations: layout", () => {
  const nodes = [
    { id: "Tenancy", label: "Tenancy" },
    { id: "A", label: "A" },
    { id: "B", label: "B" },
    { id: "C", label: "C" },
  ];

  it("puts the described module in the centre and the others around it", () => {
    const laidOut = layoutNodes(nodes, "Tenancy");
    const self = laidOut.find((node) => node.id === "Tenancy");
    const others = laidOut.filter((node) => !node.isSelf);

    expect(self?.isSelf).toBe(true);
    expect(others.length).toBe(3);
    // Every other node sits at the same distance from the centre.
    const distances = others.map((node) => {
      const dx = node.x + 75 - (self!.x + 75);
      const dy = node.y + 19 - (self!.y + 19);
      return Math.round(Math.hypot(dx, dy));
    });
    expect(new Set(distances).size).toBe(1);
  });

  it("spreads the others apart rather than stacking them", () => {
    const laidOut = layoutNodes(nodes, "Tenancy");
    const places = laidOut.filter((node) => !node.isSelf).map((node) => `${Math.round(node.x)},${Math.round(node.y)}`);
    expect(new Set(places).size).toBe(3);
  });

  it("survives a single node", () => {
    const laidOut = layoutNodes([{ id: "Tenancy", label: "Tenancy" }], "Tenancy");
    expect(laidOut.length).toBe(1);
    expect(laidOut[0].isSelf).toBe(true);
  });

  it("keeps every node when two share a label", () => {
    const laidOut = layoutNodes(
      [
        { id: "T", label: "T" },
        { id: "X", label: "X" },
        { id: "X2", label: "X" },
      ],
      "T"
    );
    expect(laidOut.length).toBe(3);
  });
});
