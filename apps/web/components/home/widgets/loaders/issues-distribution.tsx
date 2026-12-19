/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { range } from "lodash-es";
// ui
import { Loader } from "@plane/blocks/skeleton";

export function IssuesDistributionWidgetLoader() {
  return (
    <Loader className="flex items-center gap-5">
      <Loader.Item width="96px" height="96px" className="rounded-full" />
      <div className="flex w-full flex-col gap-2">
        {range(4).map((index) => (
          <Loader.Item key={index} width="100%" height="12px" />
        ))}
      </div>
    </Loader>
  );
}
