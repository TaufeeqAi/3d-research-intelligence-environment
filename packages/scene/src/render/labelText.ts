/**
 * What a label on the map may contain: characters that the bundled fonts can draw.
 *
 * The typesetter looks for a font on a public server for every character its own fonts lack.
 * Titles and names come from papers, so any paper could make the browser of everybody who opens
 * the map call that server; and where the call is not allowed, as in the desktop app, the label
 * is never drawn at all. So nothing else is handed to it. The inspector beside the map and the
 * list view show the whole text in the fonts of the system.
 */

/** Code points of inter-latin-500-normal.woff that labels use. */
export const LATIN: readonly (readonly [number, number])[] = [
  [0x20, 0x7e],
  [0xa1, 0xac],
  [0xae, 0xff],
  [0x131, 0x131],
  [0x152, 0x153],
  [0x2013, 0x2014],
  [0x2018, 0x201a],
  [0x201c, 0x201e],
  [0x2022, 0x2022],
  [0x2026, 0x2026],
  [0x2032, 0x2033],
  [0x2039, 0x203a],
  [0x20ac, 0x20ac],
  [0x2122, 0x2122],
  [0x2191, 0x2191],
  [0x2193, 0x2193],
  [0x2212, 0x2212],
];

/** Code points of inter-greek-500-normal.woff that labels use: "β-VAE" is a common name. */
export const GREEK: readonly (readonly [number, number])[] = [
  [0x384, 0x38a],
  [0x38c, 0x38c],
  [0x38e, 0x3a1],
  [0x3a3, 0x3d6],
  [0x3f0, 0x3f5],
];

const DRAWABLE = [...LATIN, ...GREEK];

function isDrawable(character: string): boolean {
  const code = character.codePointAt(0)!;
  return DRAWABLE.some(([start, end]) => start <= code && code <= end);
}

/** One line of text for the map; what cannot be drawn there becomes "…". */
export function labelText(text: string): string {
  let result = "";
  for (const character of text.normalize("NFC").replace(/\s+/g, " ").trim()) {
    if (isDrawable(character)) {
      result += character;
      continue;
    }
    // "š" is drawn as "s", "ﬁ" as "fi", "²" stays.
    const plain = character.normalize("NFKD").replace(/\p{M}/gu, "");
    if (plain && [...plain].every(isDrawable)) result += plain;
    else if (!/\p{M}|\p{C}/u.test(character) && !result.endsWith("…")) result += "…";
  }
  return result;
}
