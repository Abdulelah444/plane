/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useMemo, useState } from "react";
import { observer } from "mobx-react";
import { ClipboardOutline, ExportOutline, HistoryOutline } from "@makeplane/propel/icons";
// plane imports
import { setToast } from "@plane/blocks/toast";
import type { TContextMenuItem } from "@plane/blocks/context-menu";
import { Switch } from "@makeplane/propel/components/switch";
// hooks
import { useAppRouter } from "@/hooks/use-app-router";
import { usePageFilters } from "@/hooks/use-page-filters";
import { useQueryParams } from "@/hooks/use-query-params";
// plane web imports
import type { TPageNavigationPaneTab } from "@/components/pages/navigation-pane/tab-panels";
import type { EPageStoreType } from "@/hooks/store";
// store
import type { TPageInstance } from "@/store/pages/base-page";
// local imports
import type { TModulePageContext } from "../../module-page-context";
import { PageActions } from "../../dropdowns";
import { ExportPageModal } from "../../modals/export-page-modal";
import { PAGE_NAVIGATION_PANE_TABS_QUERY_PARAM } from "../../navigation-pane";

type Props = {
  page: TPageInstance;
  storeType: EPageStoreType;
  /** Extra rows for the page's "..." dropdown (module-specific actions). */
  extraOptions?: TContextMenuItem[];
  /** Present when the page is embedded in a module's Page tab. */
  moduleContext?: TModulePageContext;
};

export const PageOptionsDropdown = observer(function PageOptionsDropdown(props: Props) {
  const { page, storeType, extraOptions, moduleContext } = props;
  // states
  const [isExportModalOpen, setIsExportModalOpen] = useState(false);
  // navigation
  const router = useAppRouter();
  // store values
  const {
    name,
    isContentEditable,
    editor: { editorRef },
  } = page;
  // page filters
  const { isFullWidth, handleFullWidth, isStickyToolbarEnabled, handleStickyToolbar } = usePageFilters();
  // query params
  const { updateQueryParams } = useQueryParams();
  // menu items list
  const EXTRA_MENU_OPTIONS = useMemo(
    function EXTRA_MENU_OPTIONS(): React.ComponentProps<typeof PageActions>["extraOptions"] {
      return [
        {
          key: "full-screen",
          action: () => handleFullWidth(!isFullWidth),
          title: "Full width",
          // The row itself does the toggling; the switch is the state readout at the row's end.
          customContent: (
            <span className="pointer-events-none">
              <Switch size="sm" checked={isFullWidth} aria-hidden tabIndex={-1} />
            </span>
          ),
        },
        {
          key: "sticky-toolbar",
          action: () => handleStickyToolbar(!isStickyToolbarEnabled),
          title: "Sticky toolbar",
          customContent: (
            <span className="pointer-events-none">
              <Switch size="sm" checked={isStickyToolbarEnabled} aria-hidden tabIndex={-1} />
            </span>
          ),
          shouldRender: isContentEditable,
        },
        {
          key: "copy-markdown",
          action: () => {
            if (!editorRef) return;
            // The toast is a claim the clipboard holds the content: only show it when it does.
            if (!editorRef.copyMarkdownToClipboard()) {
              setToast({
                type: "error",
                title: "Could not copy",
                message: "The page could not be copied to the clipboard.",
              });
              return;
            }
            setToast({
              type: "success",
              title: "Success!",
              message: "Markdown copied to clipboard.",
            });
          },
          title: "Copy markdown",
          icon: ClipboardOutline,
          shouldRender: true,
        },
        {
          key: "version-history",
          action: () => {
            // update query param to show the version history in navigation pane
            const updatedRoute = updateQueryParams({
              paramsToAdd: {
                [PAGE_NAVIGATION_PANE_TABS_QUERY_PARAM]: "version_history" satisfies TPageNavigationPaneTab,
              },
            });
            router.push(updatedRoute);
          },
          title: "Version history",
          icon: HistoryOutline,
          shouldRender: true,
        },
        {
          key: "export",
          action: () => setIsExportModalOpen(true),
          title: "Export",
          icon: ExportOutline,
          shouldRender: true,
        },
      ];
    },
    [
      handleFullWidth,
      isFullWidth,
      handleStickyToolbar,
      isStickyToolbarEnabled,
      isContentEditable,
      editorRef,
      updateQueryParams,
      router,
      setIsExportModalOpen,
    ]
  );

  return (
    <>
      <ExportPageModal
        editorRef={editorRef}
        isOpen={isExportModalOpen}
        onClose={() => setIsExportModalOpen(false)}
        pageTitle={name ?? ""}
      />
      <PageActions
        extraOptions={[...(extraOptions ?? []), ...(EXTRA_MENU_OPTIONS as TContextMenuItem[])] as TContextMenuItem[]}
        optionsOrder={[
          "full-screen",
          "sticky-toolbar",
          "copy-markdown",
          "version-history",
          "make-a-copy",
          "archive-restore",
          "delete",
          "toggle-access",
          "export",
          ...(extraOptions?.map((option) => option.key) ?? []),
        ]}
        page={page}
        storeType={storeType}
        moduleContext={moduleContext}
      />
    </>
  );
});
