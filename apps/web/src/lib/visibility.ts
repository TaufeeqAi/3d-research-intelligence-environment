import type { IngestionJob } from "@research/api-client";

import { plural } from "./format";

/**
 * What a reader should know when the text of a paper is not what its pages show. The parser
 * leaves out text that nobody can see, and marks text that lies over a picture, as in a scanned
 * paper: that text was recognized or written by a program and can differ from the picture.
 */

export const TEXT_OVER_IMAGE = "text_over_image";

export const OVER_IMAGE_WARNING =
  "This text lies over a picture, as in a scanned paper, and may differ from what the picture shows. Compare it with the page.";

/** The notices of an evidence span, as sentences. */
export const SPAN_NOTICE: Record<string, string> = {
  [TEXT_OVER_IMAGE]: OVER_IMAGE_WARNING,
  hidden_text_on_page:
    "This page also has text that does not show. It was left out of everything the system reads.",
};

/** Whether the stored checks of a citation or evidence link say its text lies over a picture. */
export function isOverImage(checks: Record<string, unknown>): boolean {
  const quotation = checks["V1"];
  if (typeof quotation !== "object" || quotation === null) return false;
  const rules = (quotation as Record<string, unknown>)["rules"];
  return Array.isArray(rules) && rules.includes(TEXT_OVER_IMAGE);
}

function pageList(pages: number[]): string {
  const sorted = [...new Set(pages)].sort((a, b) => a - b);
  const shown = sorted.slice(0, 5).join(", ");
  const rest = sorted.length > 5 ? ` and ${sorted.length - 5} more` : "";
  return `${sorted.length === 1 ? "page" : "pages"} ${shown}${rest}`;
}

function isPage(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value);
}

/** What the parser noticed about the text of an uploaded file, as sentences. */
export function visibilityNotes(job: IngestionJob): string[] {
  const outputs = job.stage_outputs;
  const notes: string[] = [];
  const hidden = outputs["hidden_text"];
  const characters = outputs["hidden_characters"];
  if (Array.isArray(hidden) && typeof characters === "number") {
    const pages = hidden
      .map((note: unknown) => (note as { page?: unknown } | null)?.page)
      .filter(isPage);
    notes.push(
      `${plural(characters, "character")} on ${pageList(pages)} cannot be seen by a reader and ${characters === 1 ? "was" : "were"} left out.`,
    );
  }
  const over = outputs["pages_with_text_over_images"];
  if (Array.isArray(over) && over.some(isPage)) {
    notes.push(
      `The text of ${pageList(over.filter(isPage))} lies over a picture and may differ from it.`,
    );
  }
  return notes;
}
