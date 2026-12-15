/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useMemo, useState } from "react";
import { observer } from "mobx-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Document, Page, pdfjs } from "react-pdf";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import { VaultService } from "@plane/services";
import type { TVaultFile } from "@plane/types";

pdfjs.GlobalWorkerOptions.workerSrc = new URL("pdfjs-dist/build/pdf.worker.min.mjs", import.meta.url).toString();

const vaultService = new VaultService();

type Props = {
  file: TVaultFile;
  workspaceSlug: string;
  projectId: string;
};

type TKind = "pdf" | "image" | "video" | "audio" | "html" | "markdown" | "code" | "csv" | "text" | "other";

const extOf = (name: string): string => (name.split(".").pop() || "").toLowerCase();

function classify(file: TVaultFile): TKind {
  const type = (file.file_type || "").toLowerCase();
  const ext = extOf(file.name);

  if (type === "application/pdf") return "pdf";
  if (type.startsWith("image/")) return "image";
  if (type.startsWith("video/")) return "video";
  if (type.startsWith("audio/")) return "audio";
  if (type === "text/html" || type === "application/xhtml+xml") return "html";
  if (ext === "md" || ext === "markdown") return "markdown";
  if (type === "text/csv" || ext === "csv") return "csv";
  if (ext === "json") return "code";
  if (type.startsWith("text/")) return "text";
  if (["js", "ts", "tsx", "jsx", "py", "go", "rs", "java", "css", "html", "xml", "yaml", "yml", "sh"].includes(ext))
    return "code";
  return "other";
}

export const FilePreview = observer(function FilePreview(props: Props) {
  const { file, workspaceSlug, projectId } = props;
  const kind = useMemo(() => classify(file), [file]);

  // Text-based previews fetch the content same-origin (no S3 CORS dependency).
  const [text, setText] = useState<string | null>(null);
  const [loadError, setLoadError] = useState(false);
  const isTextKind = ["html", "markdown", "code", "csv", "text"].includes(kind);

  useEffect(() => {
    if (!isTextKind) {
      setText(null);
      return;
    }
    let cancelled = false;
    setLoadError(false);
    setText(null);
    vaultService
      .fetchContent(workspaceSlug, projectId, file.asset_uuid)
      .then((result) => {
        if (!cancelled) setText(result.content);
        return undefined;
      })
      .catch(() => {
        if (!cancelled) setLoadError(true);
      });
    return () => {
      cancelled = true;
    };
  }, [file.asset_uuid, isTextKind, projectId, workspaceSlug]);

  const download = (
    <a
      href={vaultService.downloadUrl(workspaceSlug, projectId, file.asset_uuid)}
      className="text-caption-sm-regular text-accent-primary hover:underline"
    >
      Download
    </a>
  );

  switch (kind) {
    case "pdf":
      return (
        <div className="flex flex-col gap-2">
          <Document file={vaultService.inlineUrl(workspaceSlug, projectId, file.asset_uuid)} className="max-w-full">
            <Page pageNumber={1} width={420} />
          </Document>
          <div className="flex items-center gap-2">
            <span className="text-caption-sm-regular text-tertiary">PDF · {download}</span>
          </div>
        </div>
      );

    case "image":
      return (
        <div className="flex flex-col gap-2">
          <img
            src={vaultService.inlineUrl(workspaceSlug, projectId, file.asset_uuid)}
            alt={file.name}
            className="max-h-80 max-w-full rounded-md object-contain"
          />
          <span className="text-caption-sm-regular text-tertiary">Image · {download}</span>
        </div>
      );

    case "video":
      return (
        <div className="flex flex-col gap-2">
          {/* oxlint-disable-next-line jsx-a11y/media-has-caption -- user-uploaded media has no captions */}
          <video
            src={vaultService.inlineUrl(workspaceSlug, projectId, file.asset_uuid)}
            controls
            className="max-h-80 max-w-full rounded-md"
          />
          <span className="text-caption-sm-regular text-tertiary">Video · {download}</span>
        </div>
      );

    case "audio":
      return (
        <div className="flex flex-col gap-2">
          {/* oxlint-disable-next-line jsx-a11y/media-has-caption -- user-uploaded media has no captions */}
          <audio src={vaultService.inlineUrl(workspaceSlug, projectId, file.asset_uuid)} controls className="w-full" />
          <span className="text-caption-sm-regular text-tertiary">Audio · {download}</span>
        </div>
      );

    case "html":
      if (loadError) return <PreviewFailed download={download} />;
      // No allow-same-origin: the iframe gets an opaque origin and cannot touch
      // the app's cookies or DOM. Scripts/forms/popups are permitted.
      return (
        <div className="flex flex-col gap-2">
          <iframe
            title={file.name}
            sandbox="allow-scripts allow-forms allow-popups"
            srcDoc={text ?? ""}
            className="h-96 w-full rounded-md border border-subtle bg-layer-1"
          />
          <span className="text-caption-sm-regular text-tertiary">HTML preview · {download}</span>
        </div>
      );

    case "markdown":
      if (loadError) return <PreviewFailed download={download} />;
      return (
        <div className="prose-sm max-w-full">
          <ReactMarkdown remarkPlugins={[remarkGfm]}>{text ?? ""}</ReactMarkdown>
        </div>
      );

    case "code":
    case "text":
      if (loadError) return <PreviewFailed download={download} />;
      return (
        <pre className="max-h-80 overflow-auto rounded-md bg-layer-2 p-3 text-caption-sm-regular text-secondary">
          <code>{text ?? ""}</code>
        </pre>
      );

    case "csv":
      if (loadError) return <PreviewFailed download={download} />;
      return <CsvTable content={text ?? ""} />;

    default:
      return (
        <div className="flex flex-col items-center gap-3 py-8 text-center">
          <p className="text-body-sm-regular text-tertiary">No preview for this file type.</p>
          <Button
            variant="secondary"
            size="md"
            stretch="auto"
            label="Download"
            onClick={() => window.location.assign(vaultService.downloadUrl(workspaceSlug, projectId, file.asset_uuid))}
          />
        </div>
      );
  }
});

function PreviewFailed({ download }: { download: React.ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-2 py-8 text-center">
      <p className="text-body-sm-regular text-tertiary">This file could not be previewed.</p>
      <span>{download}</span>
    </div>
  );
}

/* oxlint-disable react/no-array-index-key -- CSV cells/rows have no natural key */
function CsvTable({ content }: { content: string }) {
  const rows = useMemo(
    () =>
      content
        .split(/\r?\n/)
        .filter((line) => line.trim())
        .map((line) => line.split(",")),
    [content]
  );
  if (rows.length === 0) return <p className="text-caption-sm-regular text-tertiary">Empty CSV.</p>;
  const header = rows[0];
  return (
    <div className="max-h-80 overflow-auto rounded-md border border-subtle">
      <table className="w-full text-caption-sm-regular">
        <thead>
          <tr>
            {header.map((cell, index) => (
              <th key={index} className="border-b border-subtle bg-surface-2 px-2 py-1 text-left text-secondary">
                {cell}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.slice(1).map((row, rowIndex) => (
            <tr key={rowIndex}>
              {row.map((cell, cellIndex) => (
                <td key={cellIndex} className="border-b border-subtle px-2 py-1 text-primary">
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
