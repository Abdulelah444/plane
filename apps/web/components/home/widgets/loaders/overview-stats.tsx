/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { range } from "lodash-es";
// ui
import { Loader } from "@plane/blocks/skeleton";

export function OverviewStatsWidgetLoader() {
  return (
    <Loader className="grid w-full grid-cols-2 gap-3 sm:grid-cols-4">
      {range(4).map((index) => (
        <Loader.Item key={index} height="76px" width="100%" />
      ))}
    </Loader>
  );
}
