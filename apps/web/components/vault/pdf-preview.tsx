/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Component, type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { Document, Page, pdfjs } from "react-pdf";
// oxlint-disable-next-line import/no-unassigned-import -- CSS side-effect imports for the text/annotation layers
import "react-pdf/dist/Page/TextLayer.css";
// oxlint-disable-next-line import/no-unassigned-import
import "react-pdf/dist/Page/AnnotationLayer.css";
// Vite resolves the worker file to a real asset URL.
// oxlint-disable-next-line import/default -- Vite's ``?url`` import yields a string, not a module
import pdfWorkerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
// plane imports
import { AddOutline, ChevronDownOutline, ChevronUpOutline, MinusOutline } from "@makeplane/propel/icons";

pdfjs.GlobalWorkerOptions.workerSrc = pdfWorkerUrl;

const MAX_DEVICE_PIXEL_RATIO = 2;
const PAGE_GAP = 12;
const PAGE_PADDING = 48;

type Props = {
  fileUrl: string;
};

const resolvedDevicePixelRatio = () =>
  Math.min((typeof window !== "undefined" && window.devicePixelRatio) || 1, MAX_DEVICE_PIXEL_RATIO);

/**
 * Self-contained PDF viewer: fit-width zoom, page navigation, and virtualized
 * page rendering so a long document mounts only the visible pages.
 */
export function PdfPreview(props: Props) {
  const { fileUrl } = props;

  const [numPages, setNumPages] = useState(0);
  const [scale, setScale] = useState(1);
  const [loadError, setLoadError] = useState(false);

  const scrollRef = useRef<HTMLDivElement | null>(null);
  const [containerWidth, setContainerWidth] = useState(0);

  // Track the scrollport width so pages always fit (never clipped on the right).
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const update = () => setContainerWidth(el.clientWidth);
    update();
    const observer = new ResizeObserver(update);
    observer.observe(el);
    return () => observer.disconnect();
  }, [numPages]);

  const pageWidth = useMemo(
    () => Math.max(160, Math.floor((containerWidth - PAGE_PADDING) * scale)),
    [containerWidth, scale]
  );

  const rowVirtualizer = useVirtualizer({
    count: numPages,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => pageWidth * 1.3 + PAGE_GAP,
    overscan: 2,
  });

  const virtualItems = rowVirtualizer.getVirtualItems();
  const visibleIndex = virtualItems[0]?.index ?? 0;
  const currentPage = numPages ? visibleIndex + 1 : 1;

  const goToPage = (next: number) => {
    const clamped = Math.max(1, Math.min(numPages, next));
    rowVirtualizer.scrollToIndex(clamped - 1, { align: "start" });
  };

  const zoom = (factor: number) =>
    setScale((current) => Math.max(0.25, Math.min(4, Math.round(current * factor * 100) / 100)));

  return (
    <PdfErrorBoundary
      fallback={
        <ErrorView>
          <p className="text-body-sm-regular text-tertiary">This PDF could not be rendered.</p>
        </ErrorView>
      }
    >
      <div className="flex h-full min-h-0 flex-col bg-[var(--background-color-layer-2)]">
        {/* Page toolbar */}
        <div className="flex shrink-0 items-center justify-between gap-2 border-b border-subtle bg-surface-1 px-2 py-1.5">
          <div className="flex items-center gap-2 text-caption-sm-regular text-secondary">
            <button
              type="button"
              className="rounded-sm p-1 text-tertiary hover:bg-layer-1 hover:text-primary disabled:opacity-40"
              onClick={() => goToPage(currentPage - 1)}
              disabled={currentPage <= 1}
              aria-label="Previous page"
            >
              <ChevronUpOutline className="size-4" />
            </button>
            <span className="tabular-nums">
              {currentPage} / {numPages || "…"}
            </span>
            <button
              type="button"
              className="rounded-sm p-1 text-tertiary hover:bg-layer-1 hover:text-primary disabled:opacity-40"
              onClick={() => goToPage(currentPage + 1)}
              disabled={currentPage >= numPages}
              aria-label="Next page"
            >
              <ChevronDownOutline className="size-4" />
            </button>
          </div>

          <div className="flex items-center gap-1 text-caption-sm-regular text-secondary">
            <button
              type="button"
              className="rounded-sm p-1 text-tertiary hover:bg-layer-1 hover:text-primary"
              onClick={() => zoom(1 / 1.2)}
              aria-label="Zoom out"
            >
              <MinusOutline className="size-4" />
            </button>
            <button
              type="button"
              className="rounded-sm px-2 py-1 text-tertiary hover:bg-layer-1 hover:text-primary"
              onClick={() => setScale(1)}
              aria-label="Fit width"
            >
              Fit
            </button>
            <button
              type="button"
              className="rounded-sm p-1 text-tertiary hover:bg-layer-1 hover:text-primary"
              onClick={() => zoom(1.2)}
              aria-label="Zoom in"
            >
              <AddOutline className="size-4" />
            </button>
            <span className="w-10 text-right tabular-nums">{Math.round(scale * 100)}%</span>
          </div>
        </div>

        {/* Pages — the Document wraps them for page context; it must own the whole scrollport. */}
        <div className="min-h-0 grow">
          {loadError ? (
            <ErrorView>
              <p className="text-body-sm-regular text-tertiary">This PDF could not be previewed.</p>
            </ErrorView>
          ) : (
            <Document
              file={fileUrl}
              // Suspense would propagate to the app-level boundary and remount
              // the whole vault on first load; load through an effect instead.
              suspense={false}
              onLoadSuccess={({ numPages: count }) => {
                setNumPages(count);
                setLoadError(false);
              }}
              onLoadError={() => setLoadError(true)}
              loading={<PdfSkeleton />}
              noData={
                <ErrorView>
                  <p className="text-body-sm-regular text-tertiary">No document.</p>
                </ErrorView>
              }
              className="h-full"
            >
              <div ref={scrollRef} className="h-full overflow-y-auto">
                {containerWidth === 0 || numPages === 0 ? (
                  <PdfSkeleton />
                ) : (
                  <div style={{ height: rowVirtualizer.getTotalSize(), position: "relative", width: "100%" }}>
                    {virtualItems.map((virtualItem) => (
                      <div
                        key={virtualItem.key}
                        data-index={virtualItem.index}
                        ref={rowVirtualizer.measureElement}
                        className="absolute top-0 left-0 flex w-full justify-center"
                        style={{ transform: `translateY(${virtualItem.start}px)`, paddingBottom: PAGE_GAP }}
                      >
                        <div className="shadow-md relative rounded-sm">
                          <Page
                            pageNumber={virtualItem.index + 1}
                            width={pageWidth}
                            devicePixelRatio={resolvedDevicePixelRatio()}
                            renderTextLayer
                            renderAnnotationLayer
                            loading={<PageLoading pageWidth={pageWidth} />}
                          />
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </Document>
          )}
        </div>
      </div>
    </PdfErrorBoundary>
  );
}

function PageLoading({ pageWidth }: { pageWidth: number }) {
  return (
    <div
      className="animate-pulse rounded-sm bg-layer-1"
      style={{ width: pageWidth, height: pageWidth * 1.3 }}
      aria-hidden
    />
  );
}

function PdfSkeleton() {
  return (
    <div className="flex h-full flex-col items-center gap-3 py-6">
      <div className="h-6 w-40 animate-pulse rounded-sm bg-layer-1" />
      <div className="h-72 w-56 animate-pulse rounded-sm bg-layer-1" />
    </div>
  );
}

function ErrorView({ children }: { children: ReactNode }) {
  return (
    <div className="flex h-full min-h-0 flex-col items-center justify-center gap-3 p-6 text-center">{children}</div>
  );
}

/** A hard PDF.js throw (worker/parse) must not crash the vault route. */
class PdfErrorBoundary extends Component<{ fallback: ReactNode; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (this.state.failed) return this.props.fallback;
    return this.props.children;
  }
}
