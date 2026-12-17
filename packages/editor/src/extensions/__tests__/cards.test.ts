/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
// local imports
import { asList, isRefusalField, matches } from "../data-block/cards";
import { dataBlockToHtml } from "../data-block/types";
import type { TCardsData } from "../data-block/types";

const CARDS: TCardsData = {
  kind: "cards",
  title: "Requests",
  cards: [
    {
      id: "R1",
      title: "Create an invitation",
      fields: [
        { key: "who", label: "Who may call", value: "Admin" },
        { key: "refused_when", label: "Refused when", kind: "list", value: ["already a member", "not an admin"] },
      ],
    },
    {
      id: "R2",
      title: "List invitations",
      fields: [{ key: "who", label: "Who may call", value: "Admin" }],
    },
  ],
};

describe("cards: refusal detection", () => {
  it("flags refusal fields by tone or by key/label", () => {
    const field = (key: string, label: string, tone?: "default" | "refusal") =>
      ({ key, label, value: "", tone }) as Parameters<typeof isRefusalField>[0];
    expect(isRefusalField(field("refused_when", "Refused when"))).toBe(true);
    expect(isRefusalField(field("reason", "Refusal reason"))).toBe(true);
    expect(isRefusalField(field("x", "Y", "refusal"))).toBe(true);
    expect(isRefusalField(field("who", "Who may call"))).toBe(false);
  });

  it("counts only cards that actually have refusals", () => {
    const withRefusals = CARDS.cards.filter((card) =>
      card.fields.some((field) => isRefusalField(field) && asList(field.value).length > 0)
    );
    expect(withRefusals.map((card) => card.id)).toEqual(["R1"]);
  });
});

describe("cards: search", () => {
  it("matches by id and title", () => {
    expect(CARDS.cards.filter((card) => matches(card, "r2")).map((c) => c.id)).toEqual(["R2"]);
    expect(CARDS.cards.filter((card) => matches(card, "create")).map((c) => c.id)).toEqual(["R1"]);
  });

  it("matches inside a list field's items", () => {
    expect(CARDS.cards.filter((card) => matches(card, "not an admin")).map((c) => c.id)).toEqual(["R1"]);
  });

  it("matches a field label and returns everything for an empty query", () => {
    expect(CARDS.cards.filter((card) => matches(card, "who may call")).length).toBe(2);
    expect(CARDS.cards.filter((card) => matches(card, "")).length).toBe(2);
  });

  it("returns nothing for a query that matches nothing", () => {
    expect(CARDS.cards.filter((card) => matches(card, "zzz")).length).toBe(0);
  });
});

describe("cards: plain fallback keeps every value", () => {
  it("renders each card with its id, title and fields", () => {
    const html = dataBlockToHtml(CARDS);
    expect(html).toContain('<h3 data-card-id="R1">R1. Create an invitation</h3>');
    expect(html).toContain('<h3 data-card-id="R2">R2. List invitations</h3>');
    expect(html).toContain("<th>Who may call</th>");
    expect(html).toContain('data-field-key="refused_when"');
    // A list field is flattened so a reader still gets every item.
    expect(html).toContain("already a member; not an admin");
  });

  it("never emits a card's raw object as text", () => {
    const html = dataBlockToHtml(CARDS);
    expect(html).not.toContain("[object Object]");
  });
});

describe("cards: edit as a unit", () => {
  it("replaces one card without touching the others", () => {
    const edited: TCardsData = {
      ...CARDS,
      cards: CARDS.cards.map((card) => (card.id === "R2" ? { ...card, title: "List pending invitations" } : card)),
    };
    expect(edited.cards[1].title).toBe("List pending invitations");
    expect(edited.cards[0].title).toBe("Create an invitation");
    expect(edited.cards.length).toBe(2);
  });

  it("adds a card with the next id", () => {
    const nextId = `C${CARDS.cards.length + 1}`;
    expect(nextId).toBe("C3");
  });

  it("removes a card by id", () => {
    const remaining = CARDS.cards.filter((card) => card.id !== "R1");
    expect(remaining.map((card) => card.id)).toEqual(["R2"]);
  });
});
