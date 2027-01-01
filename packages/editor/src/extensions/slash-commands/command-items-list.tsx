/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import {
  AiStar1Outline,
  ChatOutline,
  CodeOutline,
  DocumentationOutline,
  H1Outline,
  H2Outline,
  H3Outline,
  H4Outline,
  H5Outline,
  H6Outline,
  ImageOutline,
  ListOutline,
  MinusSquareOutline,
  NumberedListOutline,
  QuoteOutline,
  ReactionOutline,
  TableEditorOutline,
  TextOutline,
  ToDoOutline,
  WorkgraphOutline,
} from "@makeplane/propel/icons";
// constants
import { COLORS_LIST } from "@/constants/common";
// helpers
import {
  insertTableCommand,
  toggleBlockquote,
  toggleBulletList,
  toggleOrderedList,
  toggleTaskList,
  toggleHeading,
  toggleTextColor,
  toggleBackgroundColor,
  insertImage,
  insertCallout,
  setText,
  openEmojiPicker,
} from "@/helpers/editor-commands";
// plane editor extensions
import { coreEditorAdditionalSlashCommandOptions } from "@/extensions/additional-slash-command-options";
import type { TDataBlockType } from "@/extensions/data-block/types";
// types
import type { CommandProps, ISlashCommandItem, TSlashCommandSectionKeys } from "@/types";
// local types
import type { TExtensionProps, TSlashCommandAdditionalOption } from "./root";

export type TSlashCommandSection = {
  key: TSlashCommandSectionKeys;
  title?: string;
  items: ISlashCommandItem[];
};

export const getSlashCommandFilteredSections =
  (args: TExtensionProps) =>
  ({ query }: { query: string }): TSlashCommandSection[] => {
    const {
      additionalOptions: externalAdditionalOptions,
      disabledExtensions,
      flaggedExtensions,
      onPickTemplate,
      onFillFromDocument,
      onInlineEdit,
    } = args;
    // Data blocks are insertable by hand, not only through a template.
    const dataBlockCommands: {
      kind: TDataBlockType;
      title: string;
      description: string;
      searchTerms: string[];
      icon?: React.ReactElement;
    }[] = [
      {
        kind: "cards",
        title: "Cards",
        description: "A grid of titled cards with fields.",
        searchTerms: ["request", "card", "grid"],
      },
      {
        kind: "dataTable",
        title: "Table",
        description: "A real sortable table with a header row.",
        searchTerms: ["table", "rows", "columns", "grid"],
      },
      {
        kind: "coverage",
        title: "Coverage grid",
        description: "Rows from one list against columns from another.",
        searchTerms: ["coverage", "matrix", "gaps"],
      },
      {
        kind: "relations",
        title: "Relations diagram",
        description: "A node diagram drawn from a table of links.",
        searchTerms: ["relations", "diagram", "graph", "links"],
      },
      {
        kind: "openQuestions",
        title: "Open questions",
        description: "Every open marker in this document.",
        searchTerms: ["open", "questions", "todo", "tbd"],
      },
      {
        kind: "checks",
        title: "Checks",
        description: "Problems the template's checks find.",
        searchTerms: ["checks", "lint", "validation"],
      },
      {
        kind: "htmlBlock",
        title: "HTML block",
        description: "A sandboxed HTML document, shown in an isolated frame.",
        searchTerms: ["html", "iframe", "embed", "document"],
      },
      {
        kind: "mermaid",
        title: "Mermaid diagram",
        description: "A flow chart or sequence diagram drawn from Mermaid text.",
        searchTerms: ["mermaid", "diagram", "flow", "sequence", "chart"],
        icon: <WorkgraphOutline className="size-3.5" />,
      },
    ];

    const SLASH_COMMAND_SECTIONS: TSlashCommandSection[] = [
      {
        key: "general",
        items: [
          ...(onPickTemplate
            ? ([
                {
                  commandKey: "template" as const,
                  key: "template",
                  title: "Template",
                  description: "Insert a document template's sections.",
                  searchTerms: ["sections", "document", "outline"],
                  icon: <DocumentationOutline className="size-3.5" />,
                  command: async ({ editor, range }: CommandProps) => {
                    const html = await onPickTemplate();
                    if (html && range) {
                      editor.chain().focus().deleteRange(range).insertContentAt(range.from, html).run();
                    }
                  },
                },
              ] as ISlashCommandItem[])
            : []),
          ...(onFillFromDocument
            ? ([
                {
                  commandKey: "fill-from-document" as const,
                  key: "fill-from-document",
                  title: "Fill from document",
                  description: "Generate the template's sections from a source document.",
                  searchTerms: ["fill", "generate", "document", "source", "sections"],
                  icon: <DocumentationOutline className="size-3.5" />,
                  command: ({ editor, range }: CommandProps) => {
                    editor.chain().focus().deleteRange(range).run();
                    onFillFromDocument();
                  },
                },
              ] as ISlashCommandItem[])
            : []),
          ...(onInlineEdit
            ? ([
                {
                  commandKey: "ai" as const,
                  key: "ai",
                  title: "Ask AI",
                  description: "Write with AI: describe what you want, then accept or discard the draft.",
                  searchTerms: ["ai", "copilot", "write", "generate", "draft", "assistant"],
                  icon: <AiStar1Outline className="size-3.5" />,
                  command: async ({ editor, range }: CommandProps) => {
                    const document = editor.getText();
                    const html = await onInlineEdit({ task: "custom", document });
                    if (html && range) {
                      editor.chain().focus().deleteRange(range).insertContentAt(range.from, html).run();
                    }
                  },
                },
              ] as ISlashCommandItem[])
            : []),
          ...dataBlockCommands.map(
            (block) =>
              ({
                commandKey: "data-block",
                key: `data-block-${block.kind}`,
                title: block.title,
                description: block.description,
                searchTerms: [...block.searchTerms, "block", "data"],
                icon: block.icon ?? <TableEditorOutline className="size-3.5" />,
                badge: <span className="text-caption-sm-regular text-tertiary">Block</span>,
                command: ({ editor, range }: CommandProps) => {
                  editor.chain().focus().deleteRange(range).insertDataBlock({ kind: block.kind }).run();
                },
              }) as ISlashCommandItem
          ),
          {
            commandKey: "text",
            key: "text",
            title: "Text",
            description: "Just start typing with plain text.",
            searchTerms: ["p", "paragraph"],
            icon: <TextOutline className="size-3.5" />,
            command: ({ editor, range }) => setText(editor, range),
          },
          {
            commandKey: "h1",
            key: "h1",
            title: "Heading 1",
            description: "Big section heading.",
            searchTerms: ["title", "big", "large"],
            icon: <H1Outline className="size-3.5" />,
            command: ({ editor, range }) => toggleHeading(editor, 1, range),
          },
          {
            commandKey: "h2",
            key: "h2",
            title: "Heading 2",
            description: "Medium section heading.",
            searchTerms: ["subtitle", "medium"],
            icon: <H2Outline className="size-3.5" />,
            command: ({ editor, range }) => toggleHeading(editor, 2, range),
          },
          {
            commandKey: "h3",
            key: "h3",
            title: "Heading 3",
            description: "Small section heading.",
            searchTerms: ["subtitle", "small"],
            icon: <H3Outline className="size-3.5" />,
            command: ({ editor, range }) => toggleHeading(editor, 3, range),
          },
          {
            commandKey: "h4",
            key: "h4",
            title: "Heading 4",
            description: "Small section heading.",
            searchTerms: ["subtitle", "small"],
            icon: <H4Outline className="size-3.5" />,
            command: ({ editor, range }) => toggleHeading(editor, 4, range),
          },
          {
            commandKey: "h5",
            key: "h5",
            title: "Heading 5",
            description: "Small section heading.",
            searchTerms: ["subtitle", "small"],
            icon: <H5Outline className="size-3.5" />,
            command: ({ editor, range }) => toggleHeading(editor, 5, range),
          },
          {
            commandKey: "h6",
            key: "h6",
            title: "Heading 6",
            description: "Small section heading.",
            searchTerms: ["subtitle", "small"],
            icon: <H6Outline className="size-3.5" />,
            command: ({ editor, range }) => toggleHeading(editor, 6, range),
          },

          {
            commandKey: "numbered-list",
            key: "numbered-list",
            title: "Numbered list",
            description: "Create a numbered list.",
            searchTerms: ["ordered"],
            icon: <NumberedListOutline className="size-3.5" />,
            command: ({ editor, range }) => toggleOrderedList(editor, range),
          },
          {
            commandKey: "bulleted-list",
            key: "bulleted-list",
            title: "Bulleted list",
            description: "Create a bulleted list.",
            searchTerms: ["unordered", "point"],
            icon: <ListOutline className="size-3.5" />,
            command: ({ editor, range }) => toggleBulletList(editor, range),
          },
          {
            commandKey: "to-do-list",
            key: "to-do-list",
            title: "To-do list",
            description: "Create a to-do list.",
            searchTerms: ["todo", "task", "list", "check", "checkbox"],
            icon: <ToDoOutline className="size-3.5" />,
            command: ({ editor, range }) => toggleTaskList(editor, range),
          },
          {
            commandKey: "table",
            key: "table",
            title: "Table",
            description: "Create a table",
            searchTerms: ["table", "cell", "db", "data", "tabular"],
            icon: <TableEditorOutline className="size-3.5" />,
            command: ({ editor, range }) => insertTableCommand(editor, range),
          },
          {
            commandKey: "quote",
            key: "quote",
            title: "Quote",
            description: "Capture a quote.",
            searchTerms: ["blockquote"],
            icon: <QuoteOutline className="size-3.5" />,
            command: ({ editor, range }) => toggleBlockquote(editor, range),
          },
          {
            commandKey: "code",
            key: "code",
            title: "Code",
            description: "Capture a code snippet.",
            searchTerms: ["codeblock"],
            icon: <CodeOutline className="size-3.5" />,
            command: ({ editor, range }) => editor.chain().focus().deleteRange(range).toggleCodeBlock().run(),
          },
          {
            commandKey: "callout",
            key: "callout",
            title: "Callout",
            icon: <ChatOutline className="size-3.5" />,
            description: "Insert callout",
            searchTerms: ["callout", "comment", "message", "info", "alert"],
            command: ({ editor, range }: CommandProps) => insertCallout(editor, range),
          },
          {
            commandKey: "divider",
            key: "divider",
            title: "Divider",
            description: "Visually divide blocks.",
            searchTerms: ["line", "divider", "horizontal", "rule", "separate"],
            icon: <MinusSquareOutline className="size-3.5" />,
            command: ({ editor, range }) => editor.chain().focus().deleteRange(range).setHorizontalRule().run(),
          },
          {
            commandKey: "emoji",
            key: "emoji",
            title: "Emoji",
            description: "Insert an emoji",
            searchTerms: ["emoji", "icons", "reaction", "emoticon", "emotags"],
            icon: <ReactionOutline className="size-3.5" />,
            command: ({ editor, range }) => {
              openEmojiPicker(editor, range);
            },
          },
        ],
      },
      {
        key: "text-colors",
        title: "Colors",
        items: [
          {
            commandKey: "text-color",
            key: "text-color-default",
            title: "Default",
            description: "Change text color",
            searchTerms: ["color", "text", "default"],
            icon: <TextOutline className="size-3.5 text-primary" />,
            command: ({ editor, range }) => toggleTextColor(undefined, editor, range),
          },
          ...COLORS_LIST.map(
            (color) =>
              ({
                commandKey: "text-color",
                key: `text-color-${color.key}`,
                title: color.label,
                description: "Change text color",
                searchTerms: ["color", "text", color.label],

                icon: (
                  <TextOutline
                    className="size-3.5"
                    style={{
                      color: color.textColor,
                    }}
                  />
                ),

                command: ({ editor, range }) => toggleTextColor(color.key, editor, range),
              }) as ISlashCommandItem
          ),
        ],
      },
      {
        key: "background-colors",
        title: "Background colors",
        items: [
          {
            commandKey: "background-color",
            key: "background-color-default",
            title: "Default background",
            description: "Change background color",
            searchTerms: ["color", "bg", "background", "default"],
            icon: <TextOutline className="size-3.5" />,
            iconContainerStyle: {
              borderRadius: "4px",
              backgroundColor: "var(--background-color-surface-1)",
              border: "1px solid var(--border-color-strong)",
            },
            command: ({ editor, range }) => toggleTextColor(undefined, editor, range),
          },
          ...COLORS_LIST.map(
            (color) =>
              ({
                commandKey: "background-color",
                key: `background-color-${color.key}`,
                title: color.label,
                description: "Change background color",
                searchTerms: ["color", "bg", "background", color.label],
                icon: <TextOutline className="size-3.5" />,

                iconContainerStyle: {
                  borderRadius: "4px",
                  backgroundColor: color.backgroundColor,
                },

                command: ({ editor, range }) => toggleBackgroundColor(color.key, editor, range),
              }) as ISlashCommandItem
          ),
        ],
      },
    ];

    const internalAdditionalOptions: TSlashCommandAdditionalOption[] = [];
    if (!disabledExtensions?.includes("image")) {
      internalAdditionalOptions.push({
        commandKey: "image",
        key: "image",
        title: "Image",
        icon: <ImageOutline className="size-3.5" />,
        description: "Insert an image",
        searchTerms: ["img", "photo", "picture", "media", "upload"],
        command: ({ editor, range }: CommandProps) => insertImage({ editor, event: "insert", range }),
        section: "general",
        pushAfter: "code",
      });
    }

    [
      ...internalAdditionalOptions,
      ...(externalAdditionalOptions ?? []),
      ...coreEditorAdditionalSlashCommandOptions({
        disabledExtensions,
        flaggedExtensions,
      }),
    ]?.forEach((item) => {
      const sectionToPushTo = SLASH_COMMAND_SECTIONS.find((s) => s.key === item.section) ?? SLASH_COMMAND_SECTIONS[0];
      const itemIndexToPushAfter = sectionToPushTo.items.findIndex((i) => i.commandKey === item.pushAfter);
      if (itemIndexToPushAfter !== -1) {
        sectionToPushTo.items.splice(itemIndexToPushAfter + 1, 0, item);
      } else {
        sectionToPushTo.items.push(item);
      }
    });

    const filteredSlashSections = SLASH_COMMAND_SECTIONS.map((section) => ({
      key: section.key,
      title: section.title,
      items: section.items.filter((item) => {
        if (typeof query !== "string") return;

        const lowercaseQuery = query.toLowerCase();
        return (
          item.title.toLowerCase().includes(lowercaseQuery) ||
          item.description.toLowerCase().includes(lowercaseQuery) ||
          item.searchTerms.some((t) => t.includes(lowercaseQuery))
        );
      }),
    }));

    return filteredSlashSections.filter((s) => s.items.length !== 0);
  };
