/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { createContext, useCallback, useContext, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { observer } from "mobx-react";
import { useSearchParams } from "next/navigation";
// local imports
import {
  ISSUE_DESCRIPTION_HISTORY_PANEL_QUERY_PARAM,
  ISSUE_DESCRIPTION_VERSION_HISTORY_QUERY_PARAM,
  writeDescriptionHistoryPanelParam,
  writeDescriptionVersionParam,
} from "./query-param";

type TDescriptionVersionContext = {
  /** The description shows the history in place of the live description. */
  isActive: boolean;
  /** Swaps the description for its history, on the current version. */
  open: () => void;
  /** Puts the live description back. */
  close: () => void;
};

const DescriptionVersionContext = createContext<TDescriptionVersionContext>({
  isActive: false,
  open: () => undefined,
  close: () => undefined,
});

/** A work item's description history; outside a work item detail every action is a no-op. */
export const useDescriptionVersionHistory = () => useContext(DescriptionVersionContext);

/**
 * Holds whether a work item's description history is open: the sidebar's "History" row opens it and the list
 * takes the description's place, with a picked version in the preview beside it.
 *
 * The open state (`?descriptionHistory=open`) and the picked version (`?descriptionVersion=`) both ride in
 * the URL, so a link opens the history on the version it names; both are written without a router
 * navigation, which would remount the description editor the restore goes through.
 */
export const IssueDescriptionVersionHistoryProvider = observer(function IssueDescriptionVersionHistoryProvider(props: {
  children: ReactNode;
}) {
  const { children } = props;
  // navigation
  const searchParams = useSearchParams();
  const isOpenInUrl = searchParams.get(ISSUE_DESCRIPTION_HISTORY_PANEL_QUERY_PARAM) === "open";
  const hasVersionInUrl = !!searchParams.get(ISSUE_DESCRIPTION_VERSION_HISTORY_QUERY_PARAM);
  // states
  const [isOpen, setIsOpen] = useState(isOpenInUrl || hasVersionInUrl);

  const open = useCallback(() => {
    setIsOpen(true);
    writeDescriptionHistoryPanelParam(true);
  }, []);

  const close = useCallback(() => {
    setIsOpen(false);
    writeDescriptionHistoryPanelParam(false);
    writeDescriptionVersionParam(null);
  }, []);

  const value = useMemo(
    () => ({ isActive: isOpen || isOpenInUrl || hasVersionInUrl, open, close }),
    [close, hasVersionInUrl, isOpen, isOpenInUrl, open]
  );

  return <DescriptionVersionContext.Provider value={value}>{children}</DescriptionVersionContext.Provider>;
});
