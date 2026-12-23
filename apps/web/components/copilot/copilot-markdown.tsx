/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useMemo, useRef, useState } from "react";
import type { ComponentPropsWithoutRef, ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Link } from "react-router";
// plane imports
import type { TAICopilotToolResult, TCopilotVisualFence } from "@plane/types";
// local imports
import { VisualPreview } from "@/components/visuals/visual-preview";
import { visualFences, visualFromFence } from "./copilot-visual-place";
import { CopilotVisualPlace } from "./copilot-visual-place-menu";

/**
 * Answer Markdown rendering for the Copilot chat: GFM tables, task lists and
 * strikethrough, a copy button on code blocks, app-router links for internal
 * URLs, bare work-item identifiers (PROJ-12) turned into links, and **visuals
 * drawn inline**.
 *
 * A ```mermaid or ```html fence is a visual: it is drawn in the conversation
 * (plan 3a/8) with a Place menu, rather than shown as code to copy. Drawing it
 * costs nothing and writes nothing; placing it is the approved write. A ```html
 * fence only ever renders inside the sandboxed frame — never injected into this
 * page — so nothing model-authored can touch the app's DOM.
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
function CodeBlock({ children, text }: { children?: ReactNode; text?: string }) {
  const preRef = useRef<HTMLPreElement | null>(null);
  const [copied, setCopied] = useState(false);

  const copy = () => {
    const value = text ?? preRef.current?.innerText ?? "";
    if (navigator.clipboard) void navigator.clipboard.writeText(value);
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

/** The text inside a fenced block's `<code>`, for the copy button. */
function codeText(children: ReactNode): string | undefined {
  if (typeof children === "string") return children;
  if (Array.isArray(children)) return children.map(codeText).join("");
  if (children && typeof children === "object" && "props" in children) {
    const props = (children as { props?: { children?: ReactNode } }).props;
    return codeText(props?.children);
  }
  return undefined;
}

/**
 * One visual from the answer, drawn in the conversation with its Place menu.
 *
 * The visual is drawn exactly as the document would draw it (see
 * `VisualPreview`): Mermaid in the host page, HTML only in the sandboxed frame.
 */
function VisualFence(props: { language: string; code: string; caption?: string; results?: TAICopilotToolResult[] }) {
  const { language, code, caption, results } = props;
  const visual = visualFromFence(code, language, caption);
  if (!visual) return null;
  return (
    <div className="my-2">
      <VisualPreview
        visual={visual.kind === "mermaid" ? { ...visual, caption: visual.caption ?? caption } : visual}
        mermaidHeight={160}
        actions={<CopilotVisualPlace source={visual} results={results} />}
      />
    </div>
  );
}

type MarkdownProps = { node?: unknown; children?: ReactNode };
type LinkElementProps = MarkdownProps & { href?: string };
type CheckboxElementProps = MarkdownProps & { checked?: boolean; type?: string };
type PreElementProps = ComponentPropsWithoutRef<"pre"> & MarkdownProps;
type CodeElementProps = ComponentPropsWithoutRef<"code"> & MarkdownProps;

/**
 * The `pre` override: a visual fence becomes a drawing, everything else a code
 * block with a copy button. `react-markdown` hands a fence's language to its
 * `<code>` child as `className="language-…"`, which is where it is read from —
 * the fence's own content is the code child's text, never raw HTML.
 */
function PreBlock(props: PreElementProps & { renderVisual?: (language: string, code: string) => ReactNode }) {
  const { node: _node, children, renderVisual, ...rest } = props;
  const child = Array.isArray(children) ? children[0] : children;
  const childProps =
    child && typeof child === "object" && "props" in child
      ? ((child as { props: CodeElementProps }).props ?? {})
      : ({} as CodeElementProps);
  const className = typeof childProps.className === "string" ? childProps.className : "";
  const language = /language-([\w-]+)/.exec(className)?.[1] ?? "";
  if (renderVisual) {
    const drawn = renderVisual(language, codeText(childProps.children) ?? "");
    if (drawn) return <>{drawn}</>;
  }
  return (
    <CodeBlock {...rest} text={codeText(childProps.children)}>
      {children}
    </CodeBlock>
  );
}

type CopilotMarkdownProps = {
  content: string;
  workspaceSlug: string;
  projectIdentifiers: readonly string[];
  /** The tool results behind this answer (the Place menu's work-item targets). */
  results?: TAICopilotToolResult[];
  /**
   * The visuals the server recorded for this message. Absent while streaming:
   * the fences are then read from the content with the same rule.
   */
  visuals?: TCopilotVisualFence[];
};

export function CopilotMarkdown(props: CopilotMarkdownProps) {
  const { content, workspaceSlug, projectIdentifiers, results, visuals } = props;
  const markdown = useMemo(
    () => linkifyWorkItemIdentifiers(content, workspaceSlug, projectIdentifiers),
    [content, workspaceSlug, projectIdentifiers]
  );

  // The server's record wins when there is one (a reloaded message draws exactly
  // what the stream did); otherwise the same rule is applied to the content.
  const captions = useMemo(() => {
    const found = visualFences(content);
    const server = Array.isArray(visuals) ? visuals : [];
    return new Map(
      found.map((fence) => [fence.index, server.find((entry) => entry.index === fence.index)?.caption ?? fence.caption])
    );
  }, [content, visuals]);

  // Each fence is identified by its language and its own content, so the
  // drawing carries the caption of *its* fence and nothing depends on render order.
  const fenceIndex = useMemo(() => {
    const byKey = new Map<string, number>();
    for (const fence of visualFences(content)) {
      byKey.set(`${fence.language}\u0000${fence.code}`, fence.index);
    }
    return byKey;
  }, [content]);

  const renderVisual = useMemo(
    () => (language: string, code: string) => {
      const index = fenceIndex.get(`${language.toLowerCase()}\u0000${code.trim()}`);
      if (index === undefined) return null;
      return <VisualFence language={language} code={code} caption={captions.get(index)} results={results} />;
    },
    [fenceIndex, captions, results]
  );

  const components = useMemo(
    () => ({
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
      pre: ({ node: _node, children, ...rest }: MarkdownProps) => (
        <PreBlock {...(rest as PreElementProps)} renderVisual={renderVisual}>
          {children}
        </PreBlock>
      ),
      // Task-list checkboxes are read-only and non-focusable.
      input: ({ node: _node, checked, ...rest }: CheckboxElementProps) => (
        <input type="checkbox" checked={checked} readOnly tabIndex={-1} {...rest} />
      ),
    }),
    [renderVisual]
  );

  return (
    <ReactMarkdown remarkPlugins={[remarkGfm]} components={components as never}>
      {markdown}
    </ReactMarkdown>
  );
}
