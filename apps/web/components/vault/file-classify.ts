/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

export type TFileKind = "pdf" | "image" | "video" | "audio" | "html" | "markdown" | "code" | "csv" | "text" | "other";

const extOf = (name: string): string => (name.split(".").pop() || "").toLowerCase();

const CODE_EXTENSIONS = new Set([
  "js",
  "mjs",
  "cjs",
  "ts",
  "tsx",
  "jsx",
  "py",
  "go",
  "rs",
  "java",
  "c",
  "cpp",
  "h",
  "rb",
  "php",
  "sh",
  "bash",
  "zsh",
  "sql",
  "css",
  "scss",
  "less",
  "toml",
  "xml",
  "json",
  "yaml",
  "yml",
]);

const PLAIN_TEXT_EXTENSIONS = new Set(["txt", "log", "env", "ini", "conf", "text"]);

/** Language name (for highlight.js) by extension, or null when no highlight applies. */
const LANGUAGE_BY_EXTENSION: Record<string, string> = {
  js: "javascript",
  mjs: "javascript",
  cjs: "javascript",
  jsx: "javascript",
  ts: "typescript",
  tsx: "typescript",
  py: "python",
  go: "go",
  rs: "rust",
  java: "java",
  sh: "bash",
  bash: "bash",
  zsh: "bash",
  sql: "sql",
  css: "css",
  scss: "scss",
  less: "less",
  json: "json",
  yaml: "yaml",
  yml: "yaml",
  toml: "ini",
  xml: "xml",
};

/**
 * Which preview renderer a vault file uses, decided by extension first and the
 * stored content type second. Uploads frequently carry ``application/octet-stream``
 * or an empty MIME, so the extension is the reliable signal; the content type is
 * only a fallback for extensionless files (and PDFs/media, which have no text).
 */
export function classifyFileKind(name: string, fileType: string | null): TFileKind {
  const ext = extOf(name);
  const type = (fileType || "").toLowerCase();

  if (ext === "html" || ext === "htm") return "html";
  if (ext === "md" || ext === "markdown") return "markdown";
  if (ext === "csv" || ext === "tsv") return "csv";
  if (CODE_EXTENSIONS.has(ext)) return "code";
  if (PLAIN_TEXT_EXTENSIONS.has(ext)) return "text";
  if (type.startsWith("text/") && type !== "text/html") return "text";
  if (ext === "pdf" || type === "application/pdf") return "pdf";
  if (type.startsWith("image/")) return "image";
  if (type.startsWith("video/")) return "video";
  if (type.startsWith("audio/")) return "audio";
  if (type === "text/html" || type === "application/xhtml+xml") return "html";
  if (type === "application/json" || type === "application/xml") return "code";
  return "other";
}

/** highlight.js language for a code file, or null to render plain text. */
export function codeLanguageFor(name: string): string | null {
  return LANGUAGE_BY_EXTENSION[extOf(name)] ?? null;
}

/** Pretty prints JSON content; returns the input when it is not valid JSON. */
export function prettyJson(text: string): string {
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return text;
  }
}
