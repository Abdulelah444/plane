/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useMemo, useRef, useState } from "react";
import { observer } from "mobx-react";
import useSWR from "swr";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import rehypeHighlight from "rehype-highlight";
// plane imports
import { CopyOutline } from "@makeplane/propel/icons";
import { VaultService } from "@plane/services";
import type { TVaultFile } from "@plane/types";
// local imports
// oxlint-disable-next-line import/no-unassigned-import
import "./markdown-preview.css";

const vaultService = new VaultService();

type Props = {
  file: TVaultFile;
  workspaceSlug: string;
  projectId: string;
  content: string;
};

const FRONTMATTER_RE = /^---\s*\r?\n([\s\S]*?)\r?\n---\s*\r?\n?/;

function splitFrontmatter(content: string): { body: string; fields: { key: string; value: string }[] } {
  const match = content.match(FRONTMATTER_RE);
  if (!match) return { body: content, fields: [] };
  const fields = match[1]
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line && !line.startsWith("#"))
    .map((line) => {
      const index = line.indexOf(":");
      if (index === -1) return { key: line, value: "" };
      return {
        key: line.slice(0, index).trim(),
        value: line
          .slice(index + 1)
          .trim()
          .replace(/^["']|["']$/g, ""),
      };
    })
    .filter((field) => field.key);
  return { body: content.slice(match[0].length), fields };
}

const isRelativeUrl = (url: string) =>
  !/^(https?:)?\/\//i.test(url) && !url.startsWith("/") && !url.startsWith("#") && !url.startsWith("data:");

export const MarkdownPreview = observer(function MarkdownPreview(props: Props) {
  const { file, workspaceSlug, projectId, content } = props;
  const [viewSource, setViewSource] = useState(false);

  const siblingFilesKey = `VAULT_FILES_${workspaceSlug}_${projectId}`;
  const { data: files } = useSWR(siblingFilesKey, () => vaultService.listFiles(workspaceSlug, projectId));

  const { body, fields } = useMemo(() => splitFrontmatter(content), [content]);

  // Relative image/link targets resolve against the markdown file's own vault folder.
  const fileByName = useMemo(() => {
    const map = new Map<string, TVaultFile>();
    for (const sibling of files ?? []) {
      if (sibling.folder_id !== file.folder_id) continue;
      map.set(sibling.name, sibling);
    }
    return map;
  }, [files, file.folder_id]);

  const resolveUrl = (url: string): string => {
    if (!isRelativeUrl(url)) return url;
    const sibling = fileByName.get(url);
    if (!sibling) return url;
    return vaultService.inlineUrl(workspaceSlug, projectId, sibling.asset_uuid);
  };

  const components = useMemo(() => {
    return {
      pre: ({ node: _node, children, ...rest }: { node?: unknown; children?: React.ReactNode }) => (
        <CodeBlock {...rest}>{children}</CodeBlock>
      ),
      a: ({ node: _node, href, children, ...rest }: { node?: unknown; href?: string; children?: React.ReactNode }) => (
        <a href={href ? resolveUrl(href) : href} target="_blank" rel="noopener noreferrer" {...rest}>
          {children}
        </a>
      ),
      img: ({ node: _node, src, alt, ...rest }: { node?: unknown; src?: string; alt?: string }) => (
        <img src={src ? resolveUrl(src) : src} alt={alt ?? ""} loading="lazy" {...rest} />
      ),
      input: ({ node: _node, checked, ...rest }: { node?: unknown; checked?: boolean; type?: string }) => (
        <input type="checkbox" checked={checked} readOnly tabIndex={-1} {...rest} />
      ),
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fileByName, workspaceSlug, projectId]);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex shrink-0 justify-end border-b border-subtle bg-surface-1 px-2 py-1.5">
        <button
          type="button"
          className="rounded-sm px-2 py-1 text-caption-sm-regular text-tertiary hover:bg-layer-1 hover:text-primary"
          onClick={() => setViewSource((v) => !v)}
        >
          {viewSource ? "Preview" : "View source"}
        </button>
      </div>
      {viewSource ? (
        <pre className="min-h-0 grow overflow-auto bg-layer-2 p-4 text-caption-sm-regular text-secondary">
          <code>{content}</code>
        </pre>
      ) : (
        <div className="min-h-0 grow overflow-y-auto">
          <article className="mx-auto max-w-[760px] px-6 py-6">
            {fields.length > 0 && (
              <div className="mb-6 rounded-md border border-subtle bg-layer-1 p-3">
                <dl className="flex flex-col gap-1">
                  {fields.map((field) => (
                    <div key={field.key} className="flex gap-2 text-caption-sm-regular">
                      <dt className="w-32 shrink-0 font-medium text-secondary">{field.key}</dt>
                      <dd className="min-w-0 break-words text-primary">{field.value}</dd>
                    </div>
                  ))}
                </dl>
              </div>
            )}
            <div className="markdown-preview">
              <ReactMarkdown
                remarkPlugins={[remarkGfm]}
                rehypePlugins={[rehypeHighlight]}
                components={components as never}
              >
                {body}
              </ReactMarkdown>
            </div>
          </article>
        </div>
      )}
    </div>
  );
});

function CodeBlock({ children }: { children?: React.ReactNode }) {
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
        className="absolute top-2 right-2 inline-flex items-center gap-1 rounded-sm border border-subtle bg-layer-1 px-1.5 py-0.5 text-caption-sm-regular text-tertiary opacity-0 transition-opacity group-hover/code:opacity-100 hover:text-primary"
        onClick={copy}
      >
        <CopyOutline className="size-3" />
        {copied ? "Copied" : "Copy"}
      </button>
      <pre ref={preRef}>{children}</pre>
    </div>
  );
}
