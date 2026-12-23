/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type * as React from "react";
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
// plane imports
import {
  ContextMenu as PropelContextMenu,
  ContextMenuContent,
  ContextMenuSeparator,
} from "@makeplane/propel/components/context-menu";
// local imports
import { ContextMenuItem } from "./context-menu-item";
import { getRenderableItems, stopClickPropagation } from "./helpers";
import type { TContextMenuItem } from "./types";
import { WRITING_MENU_ROW_KEYS } from "./writing";

export type WritingMenuProps = {
  /** The element whose right clicks open the menu: the editor's own DOM node. Owned by the caller. */
  parentRef: React.RefObject<HTMLElement | null>;
  /** The rows to render, top to bottom, already in their final order. */
  items: TContextMenuItem[];
  /** Called just before the menu opens, with the right click's viewport position. */
  onBeforeOpen?: (event: MouseEvent) => void;
};

/**
 * The Plane-themed right-click menu a writing surface shows in place of the browser's own.
 *
 * Same cursor-pinned virtual anchor as `ContextMenu`, with two differences that a writing surface
 * needs: the menu re-reads its rows every time it opens (Cut and Copy enable and disable with the
 * selection, which changes between opens), and the last four clipboard rows are set apart from
 * whatever the caller appended below them.
 */
export function WritingMenu(props: WritingMenuProps) {
  const { parentRef, items, onBeforeOpen } = props;
  // states
  const [isOpen, setIsOpen] = useState(false);
  // refs
  const cursorRef = useRef({ x: 0, y: 0 });
  const onBeforeOpenRef = useRef(onBeforeOpen);
  onBeforeOpenRef.current = onBeforeOpen;
  // derived values
  const anchor = useMemo(
    () => ({
      getBoundingClientRect: () => new DOMRect(cursorRef.current.x, cursorRef.current.y, 0, 0),
    }),
    []
  );
  const renderedItems = getRenderableItems(items);
  const clipboardRowCount = renderedItems.filter((item) =>
    (WRITING_MENU_ROW_KEYS as readonly string[]).includes(item.key)
  ).length;
  // The first appended row starts the second group. When the caller appended nothing, there is no
  // separator to draw.
  const extraStartIndex = clipboardRowCount > 0 ? clipboardRowCount : renderedItems.length;

  useEffect(() => {
    const parentElement = parentRef.current;
    if (!parentElement) return;

    const handleContextMenu = (event: MouseEvent) => {
      event.preventDefault();
      event.stopPropagation();
      cursorRef.current = { x: event.clientX, y: event.clientY };
      onBeforeOpenRef.current?.(event);
      setIsOpen(true);
    };

    parentElement.addEventListener("contextmenu", handleContextMenu);
    return () => parentElement.removeEventListener("contextmenu", handleContextMenu);
  }, [parentRef]);

  return (
    <PropelContextMenu open={isOpen} onOpenChange={setIsOpen}>
      <ContextMenuContent anchor={anchor} side="bottom" align="start" sideOffset={0} onClick={stopClickPropagation}>
        {renderedItems.map((item, index) => (
          <Fragment key={item.key}>
            {index === extraStartIndex && <ContextMenuSeparator />}
            <ContextMenuItem item={item} />
          </Fragment>
        ))}
      </ContextMenuContent>
    </PropelContextMenu>
  );
}
