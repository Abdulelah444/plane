/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// assets
import { useTranslation } from "@plane/i18n";
import packageJson from "package.json";
// local imports
import { BUILD_COMMIT_SHORT } from "@/app/build-info";

export function PlaneVersionNumber() {
  const { t } = useTranslation();
  return (
    <span className="flex items-center gap-2">
      <span>
        {t("version")}: v{packageJson.version}
      </span>
      {/* The commit the running bundle was built from — lets anyone confirm
          which build is live without opening a debug panel. */}
      <span className="font-mono text-tertiary" data-testid="version-build-commit" title="Build commit">
        {BUILD_COMMIT_SHORT}
      </span>
    </span>
  );
}
