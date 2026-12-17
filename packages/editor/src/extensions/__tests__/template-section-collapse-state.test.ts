/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
// local imports
import { TemplateSectionCollapseState } from "../template-section/store";

describe("TemplateSectionCollapseState", () => {
  it("starts a newly registered section expanded", () => {
    const state = new TemplateSectionCollapseState();

    state.register("a");

    expect(state.isCollapsed("a")).toBe(false);
    expect(state.getTotal()).toBe(1);
    expect(state.getCollapsedCount()).toBe(0);
  });

  it("does not duplicate a section id on re-register", () => {
    const state = new TemplateSectionCollapseState();

    state.register("a");
    state.register("a");

    expect(state.getTotal()).toBe(1);
  });

  it("toggles a single section", () => {
    const state = new TemplateSectionCollapseState();
    state.register("a");

    state.toggle("a");
    expect(state.isCollapsed("a")).toBe(true);
    expect(state.getCollapsedCount()).toBe(1);

    state.toggle("a");
    expect(state.isCollapsed("a")).toBe(false);
  });

  it("ignores toggle for an unregistered section", () => {
    const state = new TemplateSectionCollapseState();

    state.toggle("missing");

    expect(state.isCollapsed("missing")).toBe(false);
    expect(state.getTotal()).toBe(0);
  });

  it("collapses and expands all sections", () => {
    const state = new TemplateSectionCollapseState();
    state.register("a");
    state.register("b");
    state.register("c");

    state.setAll(true);
    expect(state.getCollapsedCount()).toBe(3);
    expect(state.isCollapsed("a")).toBe(true);
    expect(state.isCollapsed("c")).toBe(true);

    state.setAll(false);
    expect(state.getCollapsedCount()).toBe(0);
    expect(state.isCollapsed("b")).toBe(false);
  });

  it("unregisters a section so it no longer counts", () => {
    const state = new TemplateSectionCollapseState();
    state.register("a");
    state.register("b");
    state.toggle("a");

    state.unregister("a");

    expect(state.getTotal()).toBe(1);
    expect(state.getCollapsedCount()).toBe(0);
  });

  it("notifies subscribers on state changes", () => {
    const state = new TemplateSectionCollapseState();
    const values: number[] = [];
    const unsubscribe = state.subscribe(() => values.push(state.getCollapsedCount()));

    state.register("a");
    state.register("b");
    state.toggle("a");

    expect(values).toContain(0);
    expect(values).toContain(1);

    const countAfterUnsubscribe = values.length;
    unsubscribe();
    state.setAll(false);

    // No further notifications after unsubscribe.
    expect(values.length).toBe(countAfterUnsubscribe);
  });
});
