/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback } from "react";
import { observer } from "mobx-react";
// plane imports
import type { EditorRefApi } from "@plane/editor";
// local imports
import { useDescriptionVersionHistory } from "./context";
import { IssueDescriptionVersionHistory } from "./root";

type Props = {
  isArchived: boolean;
  isEditable: boolean;
  issueId: string;
  projectId: string;
  /** The live description editor: the picked version is restored into it. */
  editorRef: React.RefObject<EditorRefApi | null>;
  workspaceSlug: string;
  /** Layout classes for whatever wraps the pane where it is drawn. */
  wrapperClassName?: string;
};

/**
 * The description history pane, drawn in place of the live description while it is open. Restoring writes
 * the picked version into the description editor; that save snapshots the body it replaces as a version of
 * its own, so the revert is itself revertible.
 */
export const IssueDescriptionVersionHistoryPane = observer(function IssueDescriptionVersionHistoryPane(props: Props) {
  const { editorRef, isArchived, isEditable, issueId, projectId, workspaceSlug, wrapperClassName } = props;
  // hooks
  const { close } = useDescriptionVersionHistory();

  const handleRestore = useCallback(
    async (descriptionHTML: string) => {
      const editor = editorRef.current;
      if (!editor) throw new Error("The description editor is not ready.");
      editor.setEditorValue(descriptionHTML, true);
    },
    [editorRef]
  );

  return (
    <div className={wrapperClassName}>
      <IssueDescriptionVersionHistory
        handleRestore={handleRestore}
        isArchived={isArchived}
        isEditable={isEditable}
        issueId={issueId}
        onClose={close}
        onRestoreFailed={() => undefined}
        projectId={projectId}
        workspaceSlug={workspaceSlug}
      />
    </div>
  );
});
