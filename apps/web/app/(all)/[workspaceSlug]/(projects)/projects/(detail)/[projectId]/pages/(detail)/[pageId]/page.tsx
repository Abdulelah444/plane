/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { PageHead } from "@/components/core/page-title";
import { ProjectPageDetail } from "@/components/pages/detail/project-page-detail";
import { EPageStoreType, usePage } from "@/hooks/store";
// local types
import type { Route } from "./+types/page";

const storeType = EPageStoreType.PROJECT;

export default function PageDetailsPage({ params }: Route.ComponentProps) {
  const { workspaceSlug, projectId, pageId } = params;
  const page = usePage({ pageId, storeType });

  return (
    <>
      <PageHead title={page?.name} />
      <ProjectPageDetail workspaceSlug={workspaceSlug} projectId={projectId} pageId={pageId} />
    </>
  );
}
