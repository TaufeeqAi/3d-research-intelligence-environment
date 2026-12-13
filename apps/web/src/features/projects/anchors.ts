/** In-page anchors of an answer, so a statement can point at the result or source it uses. */

/** The anchor of a reported result in an answer, for statements that state it. */
export function resultAnchor(runId: string, resultId: string): string {
  return `result-${runId}-${resultId}`;
}
