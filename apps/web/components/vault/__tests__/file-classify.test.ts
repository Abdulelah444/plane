/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
// local imports
import { classifyFileKind, codeLanguageFor, prettyJson } from "../file-classify";

describe("classifyFileKind chooses by extension first", () => {
  const octet = "application/octet-stream";

  it.each([
    ["page.html", "html"],
    ["style.htm", "html"],
    ["readme.md", "markdown"],
    ["notes.markdown", "markdown"],
    ["data.csv", "csv"],
    ["data.tsv", "csv"],
    ["config.json", "code"],
    ["config.yaml", "code"],
    ["config.yml", "code"],
    ["config.toml", "code"],
    ["feed.xml", "code"],
    ["app.ts", "code"],
    ["app.js", "code"],
    ["script.py", "code"],
    ["deploy.sh", "code"],
    ["query.sql", "code"],
    ["styles.css", "code"],
    ["notes.txt", "text"],
    ["server.log", "text"],
    [".env", "text"],
  ])("maps %s -> %s even with octet-stream type", (name, kind) => {
    expect(classifyFileKind(name, octet)).toBe(kind);
  });

  it("uses the content type when the extension carries no signal", () => {
    expect(classifyFileKind("photo", "image/png")).toBe("image");
    expect(classifyFileKind("clip", "video/mp4")).toBe("video");
    expect(classifyFileKind("audio", "audio/mpeg")).toBe("audio");
    expect(classifyFileKind("doc", "application/pdf")).toBe("pdf");
    expect(classifyFileKind("weird", "text/html")).toBe("html");
    expect(classifyFileKind("binary", "application/x-gzip")).toBe("other");
  });

  it("recognises pdf/image extensions for binary files", () => {
    expect(classifyFileKind("report.pdf", "application/pdf")).toBe("pdf");
    expect(classifyFileKind("photo.jpg", "image/jpeg")).toBe("image");
  });
});

describe("codeLanguageFor", () => {
  it("maps code extensions to a highlight language", () => {
    expect(codeLanguageFor("app.ts")).toBe("typescript");
    expect(codeLanguageFor("app.js")).toBe("javascript");
    expect(codeLanguageFor("config.yaml")).toBe("yaml");
    expect(codeLanguageFor("config.json")).toBe("json");
  });

  it("returns null for plain text", () => {
    expect(codeLanguageFor("notes.txt")).toBeNull();
    expect(codeLanguageFor("server.log")).toBeNull();
  });
});

describe("prettyJson", () => {
  it("pretty prints valid JSON", () => {
    expect(prettyJson('{"a":1,"b":[1,2]}')).toBe('{\n  "a": 1,\n  "b": [\n    1,\n    2\n  ]\n}');
  });

  it("returns invalid JSON unchanged", () => {
    expect(prettyJson("not json")).toBe("not json");
  });
});
