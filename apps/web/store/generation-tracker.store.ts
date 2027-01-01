/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { action, computed, makeObservable, observable, runInAction } from "mobx";
// plane imports
import { TemplateGenerationService } from "@plane/services";
import type { TGenerationRun } from "@plane/services";

const generationService = new TemplateGenerationService();

/** One run the app is following, wherever its panel was opened from. */
export type TTrackedRun = {
  workspaceSlug: string;
  projectId: string;
  templateId: string;
  runId: string;
  run: TGenerationRun | null;
  /** Where it came from, so a click on the indicator can return there. */
  origin: "create-modal" | "page";
  /** When following began, so an abandoned run cannot be followed forever. */
  startedAt?: number;
};

/**
 * Stop following a run when it has not moved in this long.
 *
 * A worker can die mid-run (a restart, an OOM), leaving the row "running" on the
 * server. Without a limit the indicator would pulse and poll forever, so a run
 * that reports no change for this long is dropped and the user told once.
 */
const STALE_AFTER_MS = 3 * 60 * 1000;

/** The localStorage key that keeps a run's identity across a full reload. */
const STORAGE_KEY = "plane.template-generation.runs";

/**
 * Generation runs that outlive their panel.
 *
 * A generation is a background job, so closing the modal (or minimising it) must
 * not lose sight of it. The store keeps polling every tracked run until it
 * finishes, which is what lets the app show a small "generating" indicator and a
 * running count anywhere while the modal is shut.
 */
export class GenerationTrackerStore {
  tracked: TTrackedRun[] = [];

  constructor() {
    makeObservable(this, {
      tracked: observable,
      staleNotice: observable,
      reopenRunId: observable,
      dismissNotice: action,
      // These must be computed: an observer re-renders on a dependency change,
      // and a plain getter that builds a fresh object every call does not tell
      // MobX when its inputs moved.
      isGenerating: computed,
      activeCount: computed,
      summary: computed,
      start: action,
      update: action,
      stop: action,
      restore: action,
      requestReopen: action,
      clearReopen: action,
    });
  }

  private timers = new Map<string, ReturnType<typeof setInterval>>();
  /** Last time each run's payload actually changed. */
  private lastChange = new Map<string, number>();
  /** Set when a run was dropped as stale, so the UI can say why. */
  staleNotice: string | null = null;

  /** A run the user asked to reopen (a click on the indicator). The host that
   * owns that run reads this and opens its panel on it, then clears it. */
  reopenRunId: string | null = null;

  get isGenerating(): boolean {
    return this.tracked.some((item) => item.run?.status === "running" || item.run?.status === "pending");
  }

  get activeCount(): number {
    return this.tracked.filter((item) => item.run?.status === "running" || item.run?.status === "pending").length;
  }

  /** The run that is furthest along, for a one-line summary. */
  get summary(): { done: number; total: number; heading: string } | null {
    const running = this.tracked.find((item) => item.run?.status === "running" || item.run?.status === "pending");
    if (!running?.run) return null;
    const sections = running.run.sections ?? [];
    return {
      done: sections.filter((section) => section.status === "done").length,
      total: sections.length,
      heading: sections.find((section) => section.status === "generating")?.heading ?? "",
    };
  }

  find(runId: string): TTrackedRun | undefined {
    return this.tracked.find((item) => item.runId === runId);
  }

  /** Begin following a run. Polling continues while the panel is closed. */
  start = (run: TTrackedRun) => {
    if (this.tracked.some((item) => item.runId === run.runId)) return;
    this.tracked = [...this.tracked, run];
    this.lastChange.set(run.runId, Date.now());
    const timer = setInterval(() => void this.poll(run), 1500);
    this.timers.set(run.runId, timer);
    this.persist();
  };

  update = (runId: string, next: TGenerationRun) => {
    const previous = this.tracked.find((item) => item.runId === runId)?.run;
    // Only a real change resets the staleness clock: polling the same queued
    // payload must not keep a dead run alive forever.
    if (!previous || JSON.stringify(previous) !== JSON.stringify(next)) {
      this.lastChange.set(runId, Date.now());
    }
    this.tracked = this.tracked.map((item) => (item.runId === runId ? { ...item, run: next } : item));
    if (next.status !== "running" && next.status !== "pending") this.clearTimer(runId);
    if (next.status === "running" || next.status === "pending") {
      const last = this.lastChange.get(runId) ?? Date.now();
      if (Date.now() - last > STALE_AFTER_MS) this.dropStale(runId);
    }
    this.persist();
  };

  /** Stop following a run that has stopped making progress. */
  private dropStale(runId: string) {
    this.clearTimer(runId);
    this.lastChange.delete(runId);
    this.staleNotice = "That generation stopped responding and is no longer being followed.";
    this.tracked = this.tracked.filter((item) => item.runId !== runId);
    this.persist();
  }

  /** Stop following a run and forget it. */
  stop = (runId: string) => {
    this.clearTimer(runId);
    this.lastChange.delete(runId);
    this.tracked = this.tracked.filter((item) => item.runId !== runId);
    this.persist();
  };

  dismissNotice = () => {
    this.staleNotice = null;
  };

  /** Ask the host that owns a run to reopen its panel on it. */
  requestReopen = (runId: string) => {
    this.reopenRunId = runId;
  };

  clearReopen = () => {
    this.reopenRunId = null;
  };

  /**
   * Restore runs from a previous page load and re-fetch them from the server.
   *
   * A full reload empties memory, but the run lives on the server. The stored
   * identities are re-read here and each run re-fetched, so the indicator comes
   * back and a click reopens the same run. Runs that no longer exist (accepted,
   * dismissed, or cleaned up) are dropped.
   */
  restore = () => {
    const stored = this.readStored();
    for (const item of stored) {
      if (this.tracked.some((existing) => existing.runId === item.runId)) continue;
      this.tracked = [...this.tracked, { ...item, run: null }];
      this.lastChange.set(item.runId, Date.now());
      const timer = setInterval(() => void this.poll({ ...item, run: null }), 1500);
      this.timers.set(item.runId, timer);
      void this.poll({ ...item, run: null });
    }
  };

  private persist = () => {
    if (typeof window === "undefined") return;
    try {
      const stored = this.tracked.map(({ workspaceSlug, projectId, templateId, runId, origin }) => ({
        workspaceSlug,
        projectId,
        templateId,
        runId,
        origin,
      }));
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(stored));
    } catch {
      // localStorage can be unavailable (private mode); the run still lives on the server.
    }
  };

  private readStored = (): TTrackedRun[] => {
    if (typeof window === "undefined") return [];
    try {
      const raw = window.localStorage.getItem(STORAGE_KEY);
      if (!raw) return [];
      const parsed = JSON.parse(raw) as TTrackedRun[];
      return Array.isArray(parsed) ? parsed : [];
    } catch {
      return [];
    }
  };

  private clearTimer(runId: string) {
    const timer = this.timers.get(runId);
    if (timer) {
      clearInterval(timer);
      this.timers.delete(runId);
    }
  }

  private poll = async (run: TTrackedRun) => {
    // A run whose poll has been failing for too long is abandoned as well.
    const last = this.lastChange.get(run.runId) ?? Date.now();
    if (Date.now() - last > STALE_AFTER_MS) {
      runInAction(() => this.dropStale(run.runId));
      return;
    }
    try {
      const latest = await generationService.fetchRun(run.workspaceSlug, run.projectId, run.templateId, run.runId);
      runInAction(() => this.update(run.runId, latest));
    } catch {
      // A blip must not lose the run: keep trying until it finishes or goes stale.
    }
  };
}

/**
 * The one tracker every module graph shares.
 *
 * Resolved through `window` *before* constructing, so a second copy of this
 * module (a lazy chunk, a second bundle) adopts the existing store instead of
 * making its own — two stores would mean the indicator silently never sees the
 * panel's run.
 */
const shared = (): GenerationTrackerStore => {
  if (typeof window === "undefined") return new GenerationTrackerStore();
  const holder = window as unknown as { __planeGenerationTracker?: GenerationTrackerStore };
  if (!holder.__planeGenerationTracker) holder.__planeGenerationTracker = new GenerationTrackerStore();
  return holder.__planeGenerationTracker;
};

export const generationTracker: GenerationTrackerStore = shared();
