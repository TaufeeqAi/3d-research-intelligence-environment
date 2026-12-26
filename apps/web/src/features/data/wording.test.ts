import { describe, expect, it } from "vitest";

import { countLines, graceText, pendingTitle, sizeText } from "./wording";

describe("the words of export and deletion", () => {
  it("lists only the kinds of records that occur, with the right number", () => {
    expect(countLines({ supporting: 3, papers: 1, claims: 0, hypotheses: 2 })).toEqual([
      "1 paper",
      "2 hypotheses and experiment proposals",
      "3 supporting records",
    ]);
  });

  it("names the grace period in the largest unit that fits exactly", () => {
    expect(graceText(7 * 86_400)).toBe("7 days");
    expect(graceText(86_400)).toBe("1 day");
    expect(graceText(36 * 3_600)).toBe("36 hours");
    expect(graceText(90)).toBe("2 minutes");
    expect(graceText(0)).toBeNull();
  });

  it("does not speak of the past when a worker has not begun yet", () => {
    const now = new Date("2026-12-24T10:00:00Z");
    expect(pendingTitle("project", "2026-12-24T09:58:00Z", now)).toBe(
      "This project is about to be deleted",
    );
    expect(pendingTitle("project", "2026-12-29T10:00:00Z", now)).toMatch(/will be deleted .*5/);
  });

  it("gives sizes in steps of a thousand", () => {
    expect(sizeText(812)).toBe("812 B");
    expect(sizeText(12_400_000)).toBe("12.4 MB");
    expect(sizeText(340_000_000_000)).toBe("340 GB");
    expect(sizeText(null)).toBe("");
  });
});
