/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
// plane imports
import { useTranslation } from "@plane/i18n";
// components
import { PageHead } from "@/components/core/page-title";
import { SettingsContentWrapper } from "@/components/settings/content-wrapper";
// local imports
import { BUILD_COMMIT, BUILD_COMMIT_SHORT } from "@/app/build-info";
import { AboutSettingsHeader } from "./header";

/**
 * Settings > About: which build is running.
 *
 * Answering "is the fix live?" from inside the app needs the commit the browser
 * is actually running, which is frozen into the bundle at build time — not the
 * checkout's current commit. The short hash is shown; the full one sits beside
 * it for copying into a bug report.
 */
function AboutSettingsPage() {
  const { t } = useTranslation();

  return (
    <SettingsContentWrapper header={<AboutSettingsHeader />}>
      <PageHead title={t("workspace_settings.settings.about.title")} />
      <div className="flex w-full flex-col gap-4">
        <div className="rounded-lg border border-subtle bg-surface-1">
          <div className="flex items-center justify-between gap-4 border-b border-subtle px-4 py-3">
            <span className="text-body-sm-medium text-primary">Commit</span>
            <span className="font-mono text-body-sm-regular text-secondary select-all" data-testid="about-commit">
              {BUILD_COMMIT}
            </span>
          </div>
          <div className="flex items-center justify-between gap-4 px-4 py-3">
            <span className="text-body-sm-medium text-primary">Build</span>
            <span className="font-mono text-body-sm-regular text-secondary" data-testid="about-build">
              {BUILD_COMMIT_SHORT}
            </span>
          </div>
        </div>
        <p className="text-caption-sm-regular text-tertiary">
          The commit this browser build was made from. If it does not match the change you expect, the build has not
          been deployed.
        </p>
      </div>
    </SettingsContentWrapper>
  );
}

export default observer(AboutSettingsPage);
