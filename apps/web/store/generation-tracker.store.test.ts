import { autorun as mobxAutorun } from "mobx";
import { describe, expect, it, vi } from "vitest";
import { GenerationTrackerStore } from "./generation-tracker.store";

const run = (over: Record<string, unknown> = {}) => ({
  id: "r1",
  status: "running",
  provider: "Stub",
  model: "m",
  source_name: "s",
  source_chars: 1,
  source_truncated: false,
  source_limit: 1,
  error: "",
  sections: [
    { key: "a", heading: "A", order: 0, status: "done", html: "", markdown: "", error: "", attempts: 1, elapsed_ms: 1 },
    {
      key: "b",
      heading: "B",
      order: 1,
      status: "generating",
      html: "",
      markdown: "",
      error: "",
      attempts: 1,
      elapsed_ms: 0,
    },
  ],
  ...over,
});

describe("generation tracker", () => {
  it("reports a summary while running", () => {
    vi.useFakeTimers();
    const store = new GenerationTrackerStore();
    store.start({
      workspaceSlug: "w",
      projectId: "p",
      templateId: "t",
      runId: "r1",
      run: run() as never,
      origin: "create-modal",
    });
    expect(store.isGenerating).toBe(true);
    expect(store.summary).toEqual({ done: 1, total: 2, heading: "B" });
    store.stop("r1");
    vi.useRealTimers();
  });

  it("goes idle once the run finishes", () => {
    vi.useFakeTimers();
    const store = new GenerationTrackerStore();
    store.start({
      workspaceSlug: "w",
      projectId: "p",
      templateId: "t",
      runId: "r1",
      run: run() as never,
      origin: "create-modal",
    });
    store.update("r1", run({ status: "done" }) as never);
    expect(store.isGenerating).toBe(false);
    expect(store.summary).toBeNull();
    vi.useRealTimers();
  });
});

describe("reactivity", () => {
  it("notifies an observer when a run starts", () => {
    // MobX is the contract the indicator depends on: a plain getter would never
    // re-render it, which is what made the indicator invisible.
    const store = new GenerationTrackerStore();
    const seen: (string | null)[] = [];
    const dispose = mobxAutorun(() => {
      seen.push(store.summary ? `${store.summary.done}/${store.summary.total}` : null);
    });
    store.start({
      workspaceSlug: "w",
      projectId: "p",
      templateId: "t",
      runId: "r1",
      run: { status: "running", sections: [{ status: "done" }, { status: "generating" }] } as never,
      origin: "create-modal",
    });
    dispose();
    store.stop("r1");
    // null (idle) -> a summary once the run is tracked
    expect(seen[0]).toBeNull();
    expect(seen[seen.length - 1]).toBe("1/2");
  });
});

describe("staleness", () => {
  it("stops following a run that stops making progress", () => {
    vi.useFakeTimers();
    const store = new GenerationTrackerStore();
    store.start({
      workspaceSlug: "w",
      projectId: "p",
      templateId: "t",
      runId: "r1",
      run: run() as never,
      origin: "create-modal",
    });
    expect(store.isGenerating).toBe(true);

    // Nothing changes for longer than the deadline: the run is abandoned.
    vi.advanceTimersByTime(4 * 60 * 1000);
    store.update("r1", run() as never);

    expect(store.tracked.length).toBe(0);
    expect(store.staleNotice).toContain("stopped responding");
    vi.useRealTimers();
  });

  it("keeps following a run that keeps changing", () => {
    vi.useFakeTimers();
    const store = new GenerationTrackerStore();
    store.start({
      workspaceSlug: "w",
      projectId: "p",
      templateId: "t",
      runId: "r2",
      run: run() as never,
      origin: "create-modal",
    });
    // Real progress every two minutes for ten minutes: the payload changes
    // each time, so the run must never be treated as stale.
    for (let i = 0; i < 5; i++) {
      vi.advanceTimersByTime(2 * 60 * 1000);
      store.update("r2", run({ sections: [{ key: "a", heading: `A${i}`, status: "done" }] }) as never);
    }
    expect(store.tracked.length).toBe(1);
    store.stop("r2");
    vi.useRealTimers();
  });
});
