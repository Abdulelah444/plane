/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { observer } from "mobx-react";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogHeading,
  DialogMain,
  DialogTitle,
} from "@makeplane/propel/components/dialog";
import { setToast } from "@plane/blocks/toast";
import { TemplateService } from "@plane/services";
import type { TProjectTemplateKind } from "@plane/types";
// local imports
import { parseTemplateFile, type TProjectTemplateFileSection } from "./template-format";
import moduleDesignDocument from "./starters/module-design-document.json";

const templateService = new TemplateService();

/**
 * The starter templates that ship with the app. Each is the same JSON the
 * importer accepts, so a starter can be added by code with no special path.
 */
export const STARTER_TEMPLATES: {
  name: string;
  description: string;
  file: unknown;
}[] = [
  {
    name: "Module design document",
    description: "The ten-part plan for one module, with typed blocks and checks.",
    file: moduleDesignDocument,
  },
];

type Props = {
  workspaceSlug: string;
  projectId: string;
  onAdded: () => void;
  /** Existing live template names, so a starter already present can say so. */
  existingNames: string[];
};

/** "Add starter template": one tap adds a shipped template to the project. */
export const StarterTemplates = observer(function StarterTemplates(props: Props) {
  const { workspaceSlug, projectId, onAdded, existingNames } = props;
  const [isOpen, setIsOpen] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);

  const addStarter = async (starter: (typeof STARTER_TEMPLATES)[number]) => {
    const result = parseTemplateFile(JSON.stringify(starter.file));
    if (!result.ok) {
      setToast({
        type: "error",
        title: "Starter template is invalid",
        message: result.errors.map((error) => error.message).join(" "),
      });
      return;
    }

    const { name, kind, description, rules, sections } = result.template;
    setBusy(starter.name);
    try {
      await templateService.create(workspaceSlug, projectId, {
        name,
        kind: kind as TProjectTemplateKind,
        is_default: false,
        description: description ?? starter.description,
        rules,
        sections: sections.map((section: TProjectTemplateFileSection, order: number) => ({
          key: section.key,
          heading: section.heading,
          placeholder: section.placeholder ?? "",
          prompt: section.prompt ?? "",
          blocks: section.blocks ?? [],
          source: section.source ?? "generated",
          collector: section.collector ?? "",
          coverage: section.coverage ?? [],
          order,
        })),
      });
      setToast({ type: "success", title: "Added", message: `“${name}” was added to this project.` });
      setIsOpen(false);
      onAdded();
    } catch (caught) {
      setToast({
        type: "error",
        title: "Could not add the template",
        message:
          typeof caught === "object" && caught && "error" in caught
            ? String((caught as { error: unknown }).error)
            : "The server rejected the template.",
      });
    } finally {
      setBusy(null);
    }
  };

  return (
    <>
      <Button
        variant="secondary"
        size="md"
        stretch="auto"
        label="Add starter template"
        onClick={() => setIsOpen(true)}
      />
      <Dialog open={isOpen} onOpenChange={setIsOpen}>
        <DialogContent size="lg">
          <DialogMain>
            <DialogHeader>
              <DialogHeading>
                <DialogTitle>Starter templates</DialogTitle>
              </DialogHeading>
            </DialogHeader>
            <div className="flex flex-col gap-2 px-4 pb-4">
              <p className="text-body-sm-regular text-tertiary">
                One tap adds a template to this project. You can edit it afterwards.
              </p>
              {STARTER_TEMPLATES.map((starter) => {
                const already = existingNames.includes(starter.name);
                return (
                  <div
                    key={starter.name}
                    className="flex flex-col gap-2 rounded-sm border border-subtle p-2 sm:flex-row sm:items-center sm:justify-between"
                  >
                    <div className="flex min-w-0 flex-col">
                      <span className="truncate text-body-sm-medium text-primary">{starter.name}</span>
                      <span className="text-caption-sm-regular text-tertiary">{starter.description}</span>
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                      {already ? (
                        // Names are unique per kind, so re-adding the same name
                        // could only fail: say it is already there, no button.
                        <span className="text-caption-sm-regular text-tertiary">Already in this project</span>
                      ) : (
                        <Button
                          variant="primary"
                          size="sm"
                          stretch="auto"
                          label="Add"
                          loading={busy === starter.name}
                          onClick={() => void addStarter(starter)}
                        />
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </DialogMain>
        </DialogContent>
      </Dialog>
    </>
  );
});
