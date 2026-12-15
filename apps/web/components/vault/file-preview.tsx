/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useMemo, useState } from "react";
import { observer } from "mobx-react";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import { VaultService } from "@plane/services";
import type { TVaultFile } from "@plane/types";
// local imports
import { CodePreview } from "./code-preview";
import { CsvPreview } from "./csv-preview";
import { classifyFileKind, type TFileKind } from "./file-classify";
import { HtmlPreview } from "./html-preview";
import { MarkdownPreview } from "./markdown-preview";
import { PdfPreview } from "./pdf-preview";

const vaultService = new VaultService();

type Props = {
  file: TVaultFile;
  workspaceSlug: string;
  projectId: string;
  /** Full-screen viewers render at real width rather than panel-fit. */
  fullscreen?: boolean;
};

export type { TFileKind } from "./file-classify";

export function classifyFile(file: TVaultFile): TFileKind {
  return classifyFileKind(file.name, file.file_type);
}

export const FilePreview = observer(function FilePreview(props: Props) {
  const { file, workspaceSlug, projectId, fullscreen = false } = props;
  const kind = useMemo(() => classifyFile(file), [file]);

  // Text-based previews fetch the content same-origin (no S3 CORS dependency).
  const [text, setText] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<{ status: number; message: string } | null>(null);
  const [loading, setLoading] = useState(false);
  const [truncated, setTruncated] = useState(false);
  const [retryToken, setRetryToken] = useState(0);
  const isTextKind = ["html", "markdown", "code", "csv", "text"].includes(kind);

  useEffect(() => {
    if (!isTextKind) {
      setText(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setLoadError(null);
    setTruncated(false);
    setText(null);
    vaultService
      .fetchContent(workspaceSlug, projectId, file.id)
      .then((result) => {
        if (!cancelled) {
          setText(result.content);
          setTruncated(result.truncated);
          setLoading(false);
        }
        return undefined;
      })
      .catch((error: { status: number; message: string }) => {
        if (!cancelled) {
          setLoadError({ status: error.status, message: error.message });
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [file.id, isTextKind, projectId, workspaceSlug, retryToken]);

  const download = (
    <a
      href={vaultService.downloadUrl(workspaceSlug, projectId, file.asset_uuid)}
      className="text-caption-sm-regular text-accent-primary hover:underline"
    >
      Download
    </a>
  );

  // Status line so a blank preview is always explainable: loading / loaded N
  // bytes / error status + message. Rendered in production too so a failed
  // text preview never hides its reason.
  const statusLine = (
    <div
      className="shrink-0 border-b border-subtle bg-surface-1 px-2 py-1 text-caption-sm-regular text-tertiary"
      data-testid="vault-preview-statusline"
    >
      {loading
        ? "Loading…"
        : loadError
          ? `Error ${loadError.status > 0 ? `${loadError.status} ` : ""}- ${loadError.message}`
          : text !== null
            ? `Loaded ${new TextEncoder().encode(text).length} bytes${truncated ? " (truncated)" : ""}`
            : "Ready"}
    </div>
  );

  if (loadError) {
    return (
      <PreviewFailed
        status={loadError.status}
        message={loadError.message}
        download={download}
        onRetry={() => setRetryToken((token) => token + 1)}
      />
    );
  }

  switch (kind) {
    case "pdf":
      return <PdfPreview fileUrl={vaultService.inlineUrl(workspaceSlug, projectId, file.asset_uuid)} />;

    case "image":
      return (
        <div className="flex h-full flex-col gap-2 bg-[var(--background-color-layer-2)] p-4">
          <img
            src={vaultService.inlineUrl(workspaceSlug, projectId, file.asset_uuid)}
            alt={file.name}
            className="max-h-full max-w-full rounded-md object-contain"
          />
          <span className="text-caption-sm-regular text-tertiary">Image · {download}</span>
        </div>
      );

    case "video":
      return (
        <div className="flex h-full flex-col gap-2 bg-[var(--background-color-layer-2)] p-4">
          {/* oxlint-disable-next-line jsx-a11y/media-has-caption -- user-uploaded media has no captions */}
          <video
            src={vaultService.inlineUrl(workspaceSlug, projectId, file.asset_uuid)}
            controls
            className="max-h-full w-full rounded-md"
          />
          <span className="text-caption-sm-regular text-tertiary">Video · {download}</span>
        </div>
      );

    case "audio":
      return (
        <div className="flex h-full flex-col gap-2 p-4">
          {/* oxlint-disable-next-line jsx-a11y/media-has-caption -- user-uploaded media has no captions */}
          <audio src={vaultService.inlineUrl(workspaceSlug, projectId, file.asset_uuid)} controls className="w-full" />
          <span className="text-caption-sm-regular text-tertiary">Audio · {download}</span>
        </div>
      );

    case "html":
      return (
        <div className="flex h-full min-h-0 flex-col">
          {statusLine}
          <div className="min-h-0 grow">
            <HtmlPreview html={text ?? ""} fullscreen={fullscreen} />
          </div>
        </div>
      );

    case "markdown":
      return (
        <div className="flex h-full min-h-0 flex-col">
          {statusLine}
          <div className="min-h-0 grow">
            <MarkdownPreview file={file} workspaceSlug={workspaceSlug} projectId={projectId} content={text ?? ""} />
          </div>
        </div>
      );

    case "csv":
      return (
        <div className="flex h-full min-h-0 flex-col">
          {statusLine}
          <div className="min-h-0 grow">
            <CsvPreview file={file} workspaceSlug={workspaceSlug} projectId={projectId} content={text ?? ""} />
          </div>
        </div>
      );

    case "code":
    case "text":
      return (
        <div className="flex h-full min-h-0 flex-col">
          {statusLine}
          <div className="min-h-0 grow">
            <CodePreview name={file.name} content={text ?? ""} />
          </div>
        </div>
      );

    default:
      return (
        <div className="flex h-full flex-col items-center justify-center gap-3 p-8 text-center">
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

function PreviewFailed({
  status: httpStatus,
  message,
  download,
  onRetry,
}: {
  status: number;
  message: string;
  download: React.ReactNode;
  onRetry: () => void;
}) {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-3 p-8 text-center">
      <p className="text-body-sm-regular text-tertiary">This file could not be previewed.</p>
      <p className="text-caption-sm-regular text-tertiary">
        {httpStatus > 0 ? `${httpStatus} — ` : ""}
        {message}
      </p>
      <div className="flex items-center gap-2">
        <Button variant="secondary" size="md" stretch="auto" label="Retry" onClick={onRetry} />
        <span>{download}</span>
      </div>
    </div>
  );
}
