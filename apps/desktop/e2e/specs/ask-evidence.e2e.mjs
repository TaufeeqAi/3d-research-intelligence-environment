// Asking a question and checking its evidence: the streamed answer cites its source, and the
// citation opens the paper's PDF in the reader with the quoted passage beside it.

/* global describe, it, before */

import { browser, expect } from "@wdio/globals";

import { EVIDENCE_TEXT, P, QUESTION, SPAN, VERSION, W } from "../support/data.mjs";
import {
  button,
  currentPath,
  expectContractKept,
  field,
  goTo,
  LONG,
  region,
  signInAndWaitForHome,
} from "../support/ui.mjs";

describe("asking a question and opening its evidence", () => {
  before(async () => {
    await signInAndWaitForHome();
    await goTo(`/w/${W}/projects/${P}/ask`);
  });

  it("answers with a cited source", async () => {
    const question = await field("Question");
    await question.waitForDisplayed({ timeout: LONG });
    await question.setValue(QUESTION);
    await button("Ask").click();

    const answer = region("article", "Answer");
    await answer.waitForDisplayed({ timeout: LONG });
    expect(await answer.getText()).toContain(
      "WorldSim reports an FVD of 95.1 on BAIR Robot Pushing.",
    );
    expect(await answer.getText()).toContain(EVIDENCE_TEXT);
  });

  it("opens the cited passage in the reader", async () => {
    const answer = region("article", "Answer");
    await answer.$('.//a[normalize-space()="Open in PDF"]').click();

    await browser.waitUntil(
      async () => (await currentPath()).startsWith(`/w/${W}/read/${VERSION}`),
      {
        timeout: LONG,
        timeoutMsg: "the reader did not open",
      },
    );
    expect(await currentPath()).toContain(`span=${SPAN}`);

    // The quoted passage, next to the document.
    const evidence = region("aside", "Evidence");
    await evidence.waitForDisplayed({ timeout: LONG });
    await browser.waitUntil(async () => (await evidence.getText()).includes(EVIDENCE_TEXT), {
      timeout: LONG,
      timeoutMsg: "the evidence pane never showed the quoted passage",
    });
  });

  it("draws the PDF page", async () => {
    const page = region("section", "Document").$("canvas");
    await page.waitForDisplayed({ timeout: LONG });
    const { width, height } = await page.getSize();
    expect(width).toBeGreaterThan(100);
    expect(height).toBeGreaterThan(100);
    await expectContractKept();
  });
});
