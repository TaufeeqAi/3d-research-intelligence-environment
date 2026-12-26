import { cleanup, render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import PdfDocument from "./PdfDocument";
import { pageScale } from "./geometry";

// pdf.js needs a worker and a canvas, which jsdom lacks. The stand-in records what the viewer
// asks of it, for a document whose page is one point wide and two hundred inches high.
const pdf = vi.hoisted(() => ({
  options: [] as Record<string, unknown>[],
  page: { width: 1, height: 14_400 },
  renders: 0,
}));

vi.mock("pdfjs-dist/build/pdf.worker.min.mjs?url", () => ({ default: "worker.js" }));
vi.mock("pdfjs-dist", () => {
  const page = {
    view: [0, 0, 1, 14_400],
    getViewport: ({ scale }: { scale: number }) => ({
      width: pdf.page.width * scale,
      height: pdf.page.height * scale,
      convertToViewportPoint: (x: number, y: number) => [x * scale, y * scale],
    }),
    render: () => {
      pdf.renders += 1;
      return { promise: Promise.resolve(), cancel: () => {} };
    },
    streamTextContent: () => new ReadableStream(),
  };
  return {
    GlobalWorkerOptions: {},
    getDocument: (options: Record<string, unknown>) => {
      pdf.options.push(options);
      const document = { numPages: 1, getPage: () => Promise.resolve(page) };
      return { promise: Promise.resolve(document), destroy: () => Promise.resolve() };
    },
    TextLayer: class {
      render = () => Promise.resolve();
      cancel = () => {};
    },
  };
});

afterEach(cleanup);

describe("the PDF viewer", () => {
  it("opens an uploaded file without forms, limits its pictures and fetches nothing", () => {
    render(<PdfDocument data={new ArrayBuffer(8)} pageNumber={1} zoom={1} highlights={[]} />);
    const [options] = pdf.options;
    expect(options).toMatchObject({ enableXfa: false, useWorkerFetch: false, useWasm: false });
    expect(options!["maxImageSize"]).toBeLessThanOrEqual(100_000_000);
    // The bytes are handed over. An address would let the file decide what is loaded.
    expect(Object.keys(options!).filter((key) => /url|enableScripting/i.test(key))).toEqual([]);
  });

  it("draws a page of absurd size without asking the browser for an absurd canvas", async () => {
    const { container } = render(
      <PdfDocument data={new ArrayBuffer(8)} pageNumber={1} zoom={3} highlights={[]} />,
    );
    await waitFor(() => expect(pdf.renders).toBeGreaterThan(0));
    const canvas = container.querySelector("canvas")!;
    expect(canvas.height).toBeLessThanOrEqual(16_384);
    expect(canvas.width * canvas.height).toBeLessThanOrEqual(64_000_000);
  });
});

describe("pageScale", () => {
  it("fits an ordinary page to the width and draws it sharply", () => {
    expect(pageScale({ width: 612, height: 792 }, 918, 1, 2)).toEqual({ scale: 1.5, ratio: 2 });
  });

  it.each([
    [1, 14_400],
    [14_400, 1],
    [14_400, 14_400],
    [612, 792],
  ])("keeps a canvas for a page of %d by %d within what a browser draws", (width, height) => {
    for (const zoom of [0.5, 1, 3]) {
      const { scale, ratio } = pageScale({ width, height }, 4000, zoom, 3)!;
      const drawn = [width * scale * ratio, height * scale * ratio] as const;
      expect(Math.max(...drawn)).toBeLessThanOrEqual(16_385);
      expect(drawn[0] * drawn[1]).toBeLessThanOrEqual(64_000_100);
    }
  });

  it("draws nothing for a page without a size", () => {
    for (const page of [
      { width: 0, height: 792 },
      { width: 612, height: 0 },
      { width: Number.NaN, height: 792 },
    ]) {
      expect(pageScale(page, 800, 1, 1)).toBeNull();
    }
  });
});
