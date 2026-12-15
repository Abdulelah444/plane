/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useMemo, useState } from "react";
import hljs from "highlight.js";
// local imports
import { codeLanguageFor, prettyJson } from "./file-classify";

type Props = {
  name: string;
  content: string;
};

const escapeHtml = (text: string) => text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

function highlightHtml(code: string, language: string | null): string {
  if (!language) return escapeHtml(code);
  try {
    if (hljs.getLanguage(language)) return hljs.highlight(code, { language }).value;
  } catch {
    // fall through to auto-detect
  }
  try {
    return hljs.highlightAuto(code).value;
  } catch {
    return escapeHtml(code);
  }
}

/** A code/text viewer with a line-number gutter, syntax highlighting and a wrap toggle. */
export function CodePreview(props: Props) {
  const { name, content } = props;
  const [wrap, setWrap] = useState(false);

  const language = useMemo(() => codeLanguageFor(name), [name]);
  const display = useMemo(
    () => (name.toLowerCase().endsWith(".json") ? prettyJson(content) : content),
    [name, content]
  );
  const highlighted = useMemo(() => highlightHtml(display, language), [display, language]);
  const lineCount = useMemo(() => display.split("\n").length, [display]);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-subtle bg-surface-1 px-2 py-1.5">
        <span className="truncate text-caption-sm-regular text-tertiary">{language ?? "plain text"}</span>
        <button
          type="button"
          className="rounded-sm px-2 py-1 text-caption-sm-regular text-tertiary hover:bg-layer-1 hover:text-primary"
          onClick={() => setWrap((v) => !v)}
        >
          {wrap ? "Unwrap" : "Wrap"}
        </button>
      </div>
      <div className="min-h-0 grow overflow-auto">
        <div className="flex min-w-fit text-caption-sm-regular leading-6">
          <div className="sticky left-0 border-r border-subtle bg-surface-2 px-2 text-right text-tertiary select-none">
            {Array.from({ length: lineCount }, (_, index) => (
              <div key={index}>{index + 1}</div>
            ))}
          </div>
          <pre className="flex-1 px-3" style={{ whiteSpace: wrap ? "pre-wrap" : "pre" }}>
            <code className="hljs" dangerouslySetInnerHTML={{ __html: highlighted }} />
          </pre>
        </div>
      </div>
    </div>
  );
}
