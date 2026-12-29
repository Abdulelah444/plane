/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Component, Fragment } from "react";
import type { ErrorInfo, ReactNode } from "react";
import { observer } from "mobx-react";
import { useTranslation } from "@plane/i18n";
import { Button } from "@makeplane/propel/components/button";
import { DocumentEditor } from "@/components/editor/document/editor";
import { usePageFilters } from "@/hooks/use-page-filters";
import { useWorkspace } from "@/hooks/store/use-workspace";
import type { TPageInstance } from "@/store/pages/base-page";

type Props = {
  children: ReactNode;
  page: TPageInstance;
  projectId?: string;
  workspaceSlug: string;
};

type State = {
  error: Error | null;
  readOnly: boolean;
  retryKey: number;
};

/**
 * Read the stored page body read-only: the same document renderer the version
 * history uses, with editing off, so a page whose editor failed still shows
 * its content instead of a blank screen.
 */
const PageReadOnlyBody = observer(function PageReadOnlyBody(props: {
  page: TPageInstance;
  projectId?: string;
  workspaceSlug: string;
}) {
  const { page, projectId, workspaceSlug } = props;
  const { fontSize, fontStyle, isFullWidth } = usePageFilters();
  const { getWorkspaceBySlug } = useWorkspace();
  const workspaceId = getWorkspaceBySlug(workspaceSlug)?.id ?? "";
  const description = page.description_html || "<p></p>";

  return (
    <DocumentEditor
      editable={false}
      id={`${page.id}-read-only`}
      value={description}
      containerClassName="p-0 pb-64 border-none"
      displayConfig={{ fontSize, fontStyle, wideLayout: isFullWidth }}
      projectId={projectId}
      workspaceId={workspaceId}
      workspaceSlug={workspaceSlug}
    />
  );
});

function PageEditorErrorFallback(props: { error: Error; onOpenReadOnly: () => void }) {
  const { error, onOpenReadOnly } = props;
  const { t } = useTranslation();

  return (
    <div className="flex h-full w-full flex-col items-start justify-center gap-3 px-6 py-10" role="alert">
      <h3 className="text-body-md-semibold text-primary">{t("page_display_error.title")}</h3>
      <p className="font-mono text-body-xs-regular break-words text-tertiary">{error.message}</p>
      <Button
        variant="secondary"
        size="sm"
        stretch="auto"
        label={t("page_display_error.open_read_only")}
        onClick={onOpenReadOnly}
      />
    </div>
  );
}

/**
 * Catches a crash while rendering the page editor (a body the editor cannot
 * parse, a broken extension, a stale editor view) so the page reports what
 * happened and can still be opened read-only instead of blanking the screen.
 */
export class PageEditorErrorBoundary extends Component<Props, State> {
  state: State = { error: null, readOnly: false, retryKey: 0 };

  static getDerivedStateFromError(error: Error): Partial<State> {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    // eslint-disable-next-line no-console
    console.error("Page editor crashed", error, info);
  }

  private handleOpenReadOnly = () => {
    this.setState({ readOnly: true });
  };

  render() {
    const { error, readOnly, retryKey } = this.state;

    if (error && readOnly) {
      return (
        <div className="h-full w-full overflow-y-auto">
          <PageReadOnlyBody
            page={this.props.page}
            projectId={this.props.projectId}
            workspaceSlug={this.props.workspaceSlug}
          />
        </div>
      );
    }

    if (error) {
      return <PageEditorErrorFallback error={error} onOpenReadOnly={this.handleOpenReadOnly} />;
    }

    return <Fragment key={retryKey}>{this.props.children}</Fragment>;
  }
}
