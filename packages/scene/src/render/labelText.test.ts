import greekFont from "@fontsource/inter/files/inter-greek-500-normal.woff?inline";
import latinFont from "@fontsource/inter/files/inter-latin-500-normal.woff?inline";
import { beforeAll, describe, expect, it } from "vitest";

import { GREEK, LATIN, labelText } from "./labelText";

/** The code points a WOFF file has glyphs for: its "cmap" table, format 4. */
async function codePoints(font: string): Promise<Set<number>> {
  const buffer = await (await fetch(font)).arrayBuffer();
  const file = new DataView(buffer);
  const tables = Array.from({ length: file.getUint16(12) }, (_, k) => 44 + k * 20);
  const entry = tables.find((at) => file.getUint32(at) === 0x636d6170)!; // "cmap"
  const start = file.getUint32(entry + 4);
  let table = buffer.slice(start, start + file.getUint32(entry + 8));
  if (table.byteLength < file.getUint32(entry + 12)) {
    const unpacked = new Blob([table]).stream().pipeThrough(new DecompressionStream("deflate"));
    table = await new Response(unpacked).arrayBuffer();
  }
  const cmap = new DataView(table);
  const found = new Set<number>();
  for (let k = 0; k < cmap.getUint16(2); k++) {
    const from = cmap.getUint32(8 + k * 8);
    if (cmap.getUint16(from) !== 4) continue;
    const size = cmap.getUint16(from + 6);
    for (let segment = 0; segment < size; segment += 2) {
      const last = cmap.getUint16(from + 14 + segment);
      const first = cmap.getUint16(from + 16 + size + segment);
      const delta = cmap.getUint16(from + 16 + size * 2 + segment);
      const at = from + 16 + size * 3 + segment;
      const range = cmap.getUint16(at);
      for (let code = first; code <= last && code !== 0xffff; code++) {
        const glyph =
          range === 0 ? (code + delta) & 0xffff : cmap.getUint16(at + range + (code - first) * 2);
        if (glyph !== 0) found.add(code);
      }
    }
  }
  return found;
}

describe("labelText", () => {
  let latin: Set<number>;
  let greek: Set<number>;
  beforeAll(async () => {
    [latin, greek] = await Promise.all([codePoints(latinFont), codePoints(greekFont)]);
  });

  it("allows only characters that the bundled fonts have", () => {
    const missing = (font: Set<number>, ranges: typeof LATIN) =>
      ranges.flatMap(([start, end]) =>
        Array.from({ length: end - start + 1 }, (_, k) => start + k).filter((c) => !font.has(c)),
      );
    expect(latin.size).toBeGreaterThan(100);
    expect(greek.size).toBeGreaterThan(100);
    expect(missing(latin, LATIN)).toEqual([]);
    expect(missing(greek, GREEK)).toEqual([]);
  });

  it("keeps ordinary titles as they are", () => {
    for (const title of [
      "WorldSim: Latent Video World Models",
      "β-VAE and π0 — “towards” é è ü, 50 %",
      "FVD ↓ (lower is better) …",
    ]) {
      expect(labelText(title)).toBe(title);
    }
  });

  it("never lets a character through that would be looked up on a font server", () => {
    const allowed = new Set([...latin, ...greek]);
    let everything = "";
    for (let code = 0; code < 0x20000; code += 7) {
      if (code < 0xd800 || code > 0xdfff) everything += String.fromCodePoint(code);
    }
    const hostile = ["\n\n世界模型", "\u202eevil", "👩‍🚀 rocket", "a\u0000b", "\ud800", everything];
    for (const text of hostile) {
      const label = labelText(text);
      const strange = [...label].filter((character) => !allowed.has(character.codePointAt(0)!));
      expect(strange).toEqual([]);
    }
  });

  it("shows that something was left out, once", () => {
    expect(labelText("世界模型 for robots")).toBe("… for robots");
    expect(labelText("Mišić ﬁnds x²")).toBe("Misic finds x²");
    expect(labelText("a\n b\t c")).toBe("a b c");
  });
});
