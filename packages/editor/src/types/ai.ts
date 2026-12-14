/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

export type TAIMenuProps = {
  isOpen: boolean;
  onClose: () => void;
};

export type TAIHandler = {
  menu?: (props: TAIMenuProps) => React.ReactNode;
  /**
   * Current prompt version for a section key. A section block whose stored
   * version differs is shown with a "prompt changed" affordance so the user can
   * choose to regenerate instead of being rewritten silently.
   */
  currentSectionVersion?: (sectionKey: string) => string | undefined;
  /**
   * Regenerate one section in place. The host app owns the request; the editor
   * only decides where the result goes.
   */
  onRefreshSection?: (sectionKey: string) => void;
};
