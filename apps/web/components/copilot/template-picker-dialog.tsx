/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import useSWR from "swr";
// plane imports
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogHeading,
  DialogMain,
  DialogTitle,
} from "@makeplane/propel/components/dialog";
import { DocumentationOutline } from "@makeplane/propel/icons";
import { TemplateService } from "@plane/services";
import type { TProjectTemplate, TProjectTemplateKind } from "@plane/types";
// local imports
import { templateSectionsToHtml } from "./template-section-html";

const templateService = new TemplateService();

type Props = {
  isOpen: boolean;
  workspaceSlug: string;
  projectId: string;
  /** Which templates to offer; work items use "task", pages use "page". */
  kind: TProjectTemplateKind;
  onClose: () => void;
  /** Called with the chosen template's section HTML. */
  onPick: (html: string) => void;
};

export const TemplatePickerDialog = observer(function TemplatePickerDialog(props: Props) {
  const { isOpen, workspaceSlug, projectId, kind, onClose, onPick } = props;
  const { data } = useSWR(isOpen && projectId ? `PROJECT_TEMPLATES_${workspaceSlug}_${projectId}_${kind}` : null, () =>
    templateService.list(workspaceSlug, projectId, kind)
  );
  const templates = data ?? [];

  return (
    <Dialog
      open={isOpen}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogContent size="md">
        <DialogMain>
          <DialogHeader>
            <DialogHeading>
              <DialogTitle>Insert template</DialogTitle>
            </DialogHeading>
          </DialogHeader>
          <div className="flex max-h-80 flex-col gap-1 overflow-y-auto px-4 pb-4">
            {templates.length === 0 ? (
              <p className="py-6 text-center text-body-sm-regular text-tertiary">
                No templates yet. Create one in Project settings → Templates.
              </p>
            ) : (
              templates.map((template: TProjectTemplate) => (
                <button
                  key={template.id}
                  type="button"
                  className="flex items-start gap-2.5 rounded-md px-2 py-2 text-left hover:bg-layer-1"
                  onClick={() => {
                    onPick(templateSectionsToHtml(template.sections));
                    onClose();
                  }}
                >
                  <DocumentationOutline className="mt-0.5 size-4 shrink-0 text-accent-primary" />
                  <span className="flex min-w-0 flex-col gap-0.5">
                    <span className="truncate text-body-sm-medium text-primary">
                      {template.name}
                      {template.is_default && (
                        <span className="ml-2 text-caption-sm-regular text-tertiary">Default</span>
                      )}
                    </span>
                    <span className="truncate text-caption-sm-regular text-tertiary">
                      {template.sections.map((section) => section.heading).join(" · ") || "No sections"}
                    </span>
                  </span>
                </button>
              ))
            )}
          </div>
        </DialogMain>
      </DialogContent>
    </Dialog>
  );
});
