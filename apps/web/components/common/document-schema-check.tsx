/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect } from "react";
import { documentSchemaStore } from "@/store/document-schema.store";

/**
 * Checks once at startup that the web editor and the live service run the same
 * document schema. The result is read by the admin debug view, which warns when
 * they differ. Renders nothing.
 */
export function DocumentSchemaCheck() {
  useEffect(() => {
    void documentSchemaStore.run();
  }, []);
  return null;
}
