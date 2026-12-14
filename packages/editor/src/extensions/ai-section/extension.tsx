/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { ReactNodeViewRenderer } from "@tiptap/react";
// constants
import { CORE_EXTENSIONS } from "@/constants/extension";
// types
import type { TAIHandler } from "@/types";
// local imports
import { AISectionBlock } from "./block";
import type { TAISectionBlockProps } from "./block";
import { AISectionExtensionConfig } from "./extension-config";

declare module "@tiptap/core" {
  interface Storage {
    [CORE_EXTENSIONS.AI_SECTION]: AISectionExtensionStorage;
  }
}

export type AISectionExtensionStorage = {
  currentSectionVersion?: TAIHandler["currentSectionVersion"];
  onRefreshSection?: TAIHandler["onRefreshSection"];
};

/**
 * Section-block extension.
 *
 * The host app passes its section handlers through ``aiHandler``; the node view
 * reads them from storage, which keeps the editor package free of data fetching.
 */
export const AISectionExtension = (aiHandler?: TAIHandler) => {
  const storage: AISectionExtensionStorage = {
    currentSectionVersion: aiHandler?.currentSectionVersion,
    onRefreshSection: aiHandler?.onRefreshSection,
  };

  return AISectionExtensionConfig.extend<unknown, AISectionExtensionStorage>({
    addStorage() {
      return storage;
    },

    addNodeView() {
      return ReactNodeViewRenderer((props) => (
        <AISectionBlock {...props} node={props.node as TAISectionBlockProps["node"]} />
      ));
    },
  });
};
