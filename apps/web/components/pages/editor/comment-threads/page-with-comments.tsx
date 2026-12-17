/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { PageRoot } from "@/components/pages/editor/page-root";
import type { TPageRootProps } from "@/components/pages/editor/page-root";
// local imports
import { usePageCommentThreads } from "./provider";

type Props = Omit<TPageRootProps, "setPageEditorRef">;

/**
 * The page editor, inside its comment provider.
 *
 * It exists so the page editor can be handed the provider's editor ref without
 * the route reading a context it mounts itself.
 */
export function PageWithComments(props: Props) {
  const { setEditorRef } = usePageCommentThreads();
  return <PageRoot {...props} setPageEditorRef={setEditorRef} />;
}
