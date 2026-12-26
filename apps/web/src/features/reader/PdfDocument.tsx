import type { BoundingBox } from "@research/api-client";
import { Spinner } from "@research/ui";
import { CircleAlert } from "lucide-react";
import {
  getDocument,
  GlobalWorkerOptions,
  TextLayer,
  type PageViewport,
  type PDFDocumentProxy,
} from "pdfjs-dist";
import workerSrc from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { useEffect, useEffectEvent, useRef, useState, type CSSProperties } from "react";

import {
  cssRect,
  pageScale,
  userSpaceRect,
  viewportRect,
  type CssRect,
  type PageView,
} from "./geometry";

GlobalWorkerOptions.workerSrc = workerSrc;

export interface PdfDocumentProps {
  /** The PDF's bytes. They are copied: pdf.js hands its input to a worker. */
  data: ArrayBuffer;
  pageNumber: number;
  /** 1 fits the page to the available width. */
  zoom: number;
  highlights: readonly BoundingBox[];
  onPageCount?: (count: number) => void;
}

/**
 * What pdf.js may do with an uploaded file. It runs no scripts of the document here: only the
 * separate viewer of pdf.js has an engine for them, and neither that nor its layers for links,
 * forms and attachments are used. No address of extra data is given, so it fetches nothing.
 */
const DOCUMENT_OPTIONS = {
  enableXfa: false,
  useWorkerFetch: false,
  useWasm: false,
  // In pixels: a scan of a page at 600 dpi has 35 million. A larger picture is left out.
  maxImageSize: 100_000_000,
  canvasMaxAreaInBytes: 256 * 1024 * 1024,
} as const;

interface Rendered {
  width: number;
  height: number;
  scale: number;
  rects: CssRect[];
}

/**
 * One page of an uploaded paper, drawn by pdf.js in this browser with a selectable text layer,
 * and the evidence span's boxes drawn over it. Uploaded files are untrusted: they are parsed
 * in pdf.js's worker, without scripting or forms.
 */
export default function PdfDocument({
  data,
  pageNumber,
  zoom,
  highlights,
  onPageCount,
}: PdfDocumentProps) {
  const frame = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const textLayer = useRef<HTMLDivElement>(null);
  const [document, setDocument] = useState<PDFDocumentProxy | null>(null);
  const [width, setWidth] = useState(0);
  const [rendered, setRendered] = useState<Rendered | null>(null);
  const [error, setError] = useState<string | null>(null);
  const reportPageCount = useEffectEvent((count: number) => onPageCount?.(count));

  useEffect(() => {
    let cancelled = false;
    const task = getDocument({ data: new Uint8Array(data.slice(0)), ...DOCUMENT_OPTIONS });
    task.promise.then(
      (loaded) => {
        if (cancelled) return;
        setDocument(loaded);
        reportPageCount(loaded.numPages);
      },
      () => {
        if (!cancelled) setError("This PDF could not be displayed.");
      },
    );
    return () => {
      cancelled = true;
      void task.destroy();
    };
  }, [data]);

  useEffect(() => {
    const element = frame.current;
    if (!element) return;
    const measure = () => setWidth(Math.max(320, element.clientWidth - 2));
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const boxes = JSON.stringify(highlights);
  useEffect(() => {
    if (!document || !width || !canvas.current || !textLayer.current) return;
    let cancelled = false;
    let cancelRender: (() => void) | null = null;
    let text: TextLayer | null = null;
    const target = canvas.current;
    const layer = textLayer.current;

    void (async () => {
      try {
        const page = await document.getPage(Math.min(Math.max(1, pageNumber), document.numPages));
        if (cancelled) return;
        const size = pageScale(
          page.getViewport({ scale: 1 }),
          width,
          zoom,
          window.devicePixelRatio || 1,
        );
        if (!size) throw new Error("the page has no size");
        const { scale, ratio } = size;
        const viewport: PageViewport = page.getViewport({ scale });
        target.width = Math.floor(viewport.width * ratio);
        target.height = Math.floor(viewport.height * ratio);
        target.style.width = `${viewport.width}px`;
        target.style.height = `${viewport.height}px`;
        const task = page.render({
          canvas: target,
          viewport,
          transform: ratio === 1 ? undefined : [ratio, 0, 0, ratio, 0, 0],
        });
        cancelRender = () => task.cancel();
        await task.promise;
        if (cancelled) return;
        layer.replaceChildren();
        text = new TextLayer({
          textContentSource: page.streamTextContent(),
          container: layer,
          viewport,
        });
        await text.render();
        if (cancelled) return;
        const view = page.view as unknown as PageView;
        const rects = (JSON.parse(boxes) as BoundingBox[]).map((box) =>
          cssRect(
            viewportRect(
              userSpaceRect(box, view),
              (x, y) => viewport.convertToViewportPoint(x, y) as number[],
            ),
          ),
        );
        setRendered({ width: viewport.width, height: viewport.height, scale, rects });
      } catch (failure) {
        if (
          !cancelled &&
          !(failure instanceof Error && failure.name === "RenderingCancelledException")
        ) {
          setError("This page could not be displayed.");
        }
      }
    })();

    return () => {
      cancelled = true;
      cancelRender?.();
      text?.cancel();
    };
  }, [document, pageNumber, width, zoom, boxes]);

  useEffect(() => {
    const first = frame.current?.querySelector(".pdf-highlight");
    if (first && "scrollIntoView" in first)
      first.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [rendered]);

  const style = {
    width: rendered?.width,
    height: rendered?.height,
    "--total-scale-factor": rendered?.scale ?? 1,
    "--scale-round-x": "1px",
    "--scale-round-y": "1px",
  } as CSSProperties;

  return (
    <div ref={frame} className="pdf-frame">
      {error ? (
        <p className="m-0 mb-3 flex items-center gap-2 text-[0.8125rem] text-danger" role="alert">
          <CircleAlert aria-hidden="true" className="size-4 shrink-0" />
          {error}
        </p>
      ) : null}
      {!document && !error ? (
        <p
          className="m-0 mb-3 flex items-center gap-2 text-[0.8125rem] text-fg-muted"
          aria-busy="true"
        >
          <Spinner />
          Opening the PDF…
        </p>
      ) : null}
      <div className="pdf-page" style={style}>
        <canvas ref={canvas} aria-hidden="true" />
        <div ref={textLayer} className="textLayer" />
        {rendered?.rects.map((rect, index) => (
          <div
            key={index}
            className="pdf-highlight"
            aria-hidden="true"
            style={{ left: rect.left, top: rect.top, width: rect.width, height: rect.height }}
          />
        ))}
      </div>
    </div>
  );
}
