/**
 * A small, valid one-page PDF made on the fly, so no binary file is kept in the repository.
 * The reader renders it with pdf.js; the upload journey sends its bytes.
 */

import { Buffer } from "node:buffer";

const PAGE_WIDTH = 612;
const PAGE_HEIGHT = 792;
const LEFT = 72;
const FIRST_BASELINE = 720;
const FONT_SIZE = 14;
const LEADING = 22;

function escapeText(text) {
  return text.replace(/[\\()]/g, (character) => `\\${character}`);
}

/**
 * Where line `index` (0-based) sits on the page, in PDF points with the origin at the top left
 * (the coordinate system of the API's evidence spans).
 */
export function lineBox(index, text) {
  const baseline = PAGE_HEIGHT - (FIRST_BASELINE - index * LEADING);
  return {
    page: 1,
    x0: LEFT,
    y0: baseline - FONT_SIZE,
    // Helvetica averages about half an em per character.
    x1: Math.min(PAGE_WIDTH - LEFT, LEFT + text.length * FONT_SIZE * 0.5),
    y1: baseline + 4,
  };
}

/** The bytes of a one-page PDF that shows `lines` in Helvetica. */
export function samplePdf(lines) {
  const content = [
    "BT",
    `/F1 ${FONT_SIZE} Tf`,
    `${LEADING} TL`,
    `${LEFT} ${FIRST_BASELINE} Td`,
    ...lines.map((line) => `(${escapeText(line)}) Tj T*`),
    "ET",
  ].join("\n");
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${PAGE_WIDTH} ${PAGE_HEIGHT}] ` +
      "/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    `<< /Length ${Buffer.byteLength(content, "latin1")} >>\nstream\n${content}\nendstream`,
  ];

  // The second line marks the file as binary, as the PDF specification recommends.
  let body = "%PDF-1.7\n%âãÏÓ\n";
  const offsets = [];
  objects.forEach((object, index) => {
    offsets.push(Buffer.byteLength(body, "latin1"));
    body += `${index + 1} 0 obj\n${object}\nendobj\n`;
  });
  const xref = Buffer.byteLength(body, "latin1");
  body += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
  for (const offset of offsets) body += `${String(offset).padStart(10, "0")} 00000 n \n`;
  body += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  return Buffer.from(body, "latin1");
}
