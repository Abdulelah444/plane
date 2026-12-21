/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useMemo, useRef, useState, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Link } from "react-router";

/**
 * Answer Markdown rendering for the Copilot chat: GFM tables, task lists and
 * strikethrough, a copy button on code blocks, app-router links for internal
 * URLs, and bare work-item identifiers (PROJ-12) turned into links.
 */

/** Work-item identifiers are `IDENTIFIER-SEQUENCE`; the identifier itself never
 * contains a dash, so the split is unambiguous. */
const PROJECT_IDENTIFIER = /^[A-Za-z][A-Za-z0-9_]*$/;

const escapeRegExp = (token: string): string => token.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** The canonical app route for a work item addressed by its identifier. */
export function workItemHref(workspaceSlug: string, identifier: string): string {
  return `/${workspaceSlug}/browse/${identifier}`;
}

/**
 * Rewrite bare work-item identifiers into Markdown links, limited to project
 * identifiers that exist in this workspace. Code (fenced blocks and inline
 * spans) is left untouched so a snippet mentioning PROJ-12 is not mangled.
 * Returns the input unchanged when there is nothing to linkify.
 */
export function linkifyWorkItemIdentifiers(
  markdown: string,
  workspaceSlug: string,
  identifiers: readonly string[]
): string {
  const known = [...new Set(identifiers.filter((identifier) => PROJECT_IDENTIFIER.test(identifier)))];
  if (known.length === 0) return markdown;

  const alternatives = known.map(escapeRegExp).join("|");
  // Groups 1 and 2 protect fenced / inline code verbatim; otherwise linkify.
  const matcher = new RegExp(`(\`\`\`[\\s\\S]*?\`\`\`)|(\`[^\`\\n]+\`)|\\b(${alternatives})-([0-9]+)`, "g");

  return markdown.replace(matcher, (match, fence, codeSpan, identifier, sequence) => {
    if (fence !== undefined || codeSpan !== undefined) return match;
    const token = `${identifier}-${sequence}`;
    return `[${token}](${workItemHref(workspaceSlug, token)})`;
  });
}

/** A code block with a copy button in its top-right corner. */
function CodeBlock({ children }: { children?: ReactNode }) {
  const preRef = useRef<HTMLPreElement | null>(null);
  const [copied, setCopied] = useState(false);

  const copy = () => {
    const text = preRef.current?.innerText ?? "";
    if (navigator.clipboard) void navigator.clipboard.writeText(text);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  };

  return (
    <div className="group/code relative">
      <button
        type="button"
        onClick={copy}
        className="absolute top-2 right-2 inline-flex items-center gap-1 rounded-sm border border-subtle bg-layer-1 px-1.5 py-0.5 text-caption-sm-regular text-tertiary opacity-0 transition-opacity group-hover/code:opacity-100 hover:text-primary"
      >
        {copied ? "Copied" : "Copy"}
      </button>
      <pre ref={preRef}>{children}</pre>
    </div>
  );
}

type MarkdownProps = { node?: unknown; children?: ReactNode };
type LinkElementProps = MarkdownProps & { href?: string };
type CheckboxElementProps = MarkdownProps & { checked?: boolean; type?: string };

const components = {
  // Tables are kept scrollable instead of overflowing the chat bubble.
  table: ({ node: _node, children, ...rest }: MarkdownProps) => (
    <div className="overflow-x-auto">
      <table {...rest}>{children}</table>
    </div>
  ),
  a: ({ node: _node, href, children, ...rest }: LinkElementProps) => {
    if (href && href.startsWith("/") && !href.startsWith("//")) {
      return (
        <Link to={href} {...rest}>
          {children}
        </Link>
      );
    }
    return (
      <a href={href} target="_blank" rel="noopener noreferrer" {...rest}>
        {children}
      </a>
    );
  },
  pre: ({ node: _node, children, ...rest }: MarkdownProps) => <CodeBlock {...rest}>{children}</CodeBlock>,
  // Task-list checkboxes are read-only and non-focusable.
  input: ({ node: _node, checked, ...rest }: CheckboxElementProps) => (
    <input type="checkbox" checked={checked} readOnly tabIndex={-1} {...rest} />
  ),
};

export function CopilotMarkdown(props: {
  content: string;
  workspaceSlug: string;
  projectIdentifiers: readonly string[];
}) {
  const { content, workspaceSlug, projectIdentifiers } = props;
  const markdown = useMemo(
    () => linkifyWorkItemIdentifiers(content, workspaceSlug, projectIdentifiers),
    [content, workspaceSlug, projectIdentifiers]
  );
  return (
    <ReactMarkdown remarkPlugins={[remarkGfm]} components={components as never}>
      {markdown}
    </ReactMarkdown>
  );
}
