/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/**
 * Shared, reactive collapse state for the ``templateSection`` node views.
 *
 * Lives on the extension's storage (one instance per editor) so the per-section
 * header buttons and the floating "Collapse all" / "Expand all" control read the
 * same state. It is a plain observable on purpose: the editor package does not
 * depend on MobX directly, so React components subscribe through
 * ``useSyncExternalStore``.
 */
export class TemplateSectionCollapseState {
  /** sectionId -> collapsed */
  private sections = new Map<string, boolean>();
  private listeners = new Set<() => void>();

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  private emit = () => {
    this.listeners.forEach((listener) => listener());
  };

  /** Called when a section node view mounts; new sections start expanded. */
  register = (sectionId: string) => {
    if (this.sections.has(sectionId)) return;
    this.sections.set(sectionId, false);
    this.emit();
  };

  /** Called when a section node view unmounts (section removed). */
  unregister = (sectionId: string) => {
    if (this.sections.delete(sectionId)) {
      this.emit();
    }
  };

  isCollapsed = (sectionId: string) => this.sections.get(sectionId) ?? false;

  toggle = (sectionId: string) => {
    if (!this.sections.has(sectionId)) return;
    this.sections.set(sectionId, !this.sections.get(sectionId));
    this.emit();
  };

  setAll = (collapsed: boolean) => {
    let changed = false;
    for (const [sectionId, value] of this.sections) {
      if (value !== collapsed) {
        this.sections.set(sectionId, collapsed);
        changed = true;
      }
    }
    if (changed) {
      this.emit();
    }
  };

  getTotal = () => this.sections.size;

  getCollapsedCount = () => {
    let count = 0;
    for (const value of this.sections.values()) {
      if (value) count += 1;
    }
    return count;
  };
}
