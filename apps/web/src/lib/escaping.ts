/**
 * Text from papers and models, written into file formats that would act on it.
 *
 * On a page of this app such text is always shown as text. In a file it is read by another
 * program: a spreadsheet that runs formulas, a Markdown viewer that loads images and shows raw
 * HTML, a TeX system that runs commands. A paper can contain any of these on purpose, so every
 * value is written in a way that the program shows and does not obey.
 */

/** Characters with a meaning in Markdown, in HTML inside it, or in its math and attributes. */
const MARKDOWN_SPECIAL = /[\\`*_[\]<>|~^$&{}]/g;
/** What makes a line a heading, a list, a rule or the underline of a heading. */
const MARKDOWN_LINE_START = /^(\s*)([#+=-](?!\d)|\d{1,9}(?=[.)](?:\s|$)))/;

function escapeLine(text: string): string {
  return (
    text
      .replace(MARKDOWN_SPECIAL, "\\$&")
      // Viewers turn a bare address into a link, and some fetch a preview of it.
      .replace(/:(?=\/\/)/g, "\\:")
      .replace(/\b(www)\./gi, "$1\\.")
      .replace(MARKDOWN_LINE_START, (_match, space: string, mark: string) =>
        /\d/.test(mark) ? `${space}${mark}\\` : `${space}\\${mark}`,
      )
  );
}

/** A value inside a line of Markdown. Line breaks would start a new paragraph or list. */
export function markdownInline(text: string): string {
  return escapeLine(text.replace(/\s*[\r\n]+\s*/g, " "));
}

/** A passage as a Markdown quotation that keeps its lines. */
export function markdownQuote(text: string, indent = ""): string {
  return text
    .split(/\r\n|\r|\n/)
    .map((line) => `${indent}> ${escapeLine(line)}`)
    .join("\n");
}

/**
 * Spreadsheets run a cell that starts with one of these as a formula, also from a CSV file,
 * and a formula can send other cells to a server. The full-width forms count in some locales.
 */
const FORMULA_START = /^[\s'"]*[=+\-@\t\r\uff1d\uff0b\uff0d\uff20]/;
/** A signed number with at most a unit, as results have: "-3.2", "+1.5e-3", "-0.4 dB", "+2%". */
const SIGNED_NUMBER = /^[+-]\d[\d,]*(\.\d+)?(e[+-]?\d+)?( ?(%|[a-z]{1,12}))?$/i;

/**
 * One cell of a CSV file (RFC 4180). A value that a spreadsheet would run gets an apostrophe in
 * front, which spreadsheets read as "this is text" and which other programs show.
 */
export function csvCell(value: string): string {
  const text = FORMULA_START.test(value) && !SIGNED_NUMBER.test(value) ? `'${value}` : value;
  return /[",;\t\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

const LATEX_SPECIAL: Record<string, string> = {
  "\\": "\\textbackslash{}",
  "&": "\\&",
  "%": "\\%",
  $: "\\$",
  "#": "\\#",
  _: "\\_",
  "{": "\\{",
  "}": "\\}",
  "~": "\\textasciitilde{}",
  "^": "\\textasciicircum{}",
};

/** A value in a LaTeX table. An empty line inside it would end the row and stop the run. */
export function latexText(value: string): string {
  return value
    .replace(/\s*[\r\n]+\s*/g, " ")
    .replace(/[\\&%$#_{}~^]/g, (character) => LATEX_SPECIAL[character] ?? character);
}
