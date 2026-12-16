// Importing a PDF from this computer: the native file chooser (replaced in this build by the
// file named in RESEARCH_DESKTOP_E2E_PICK) hands the file to the app, the app uploads exactly
// its bytes through the same API call as the web app, and follows ingestion to the end.

/* global describe, it, before */

import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";

import { $, browser, expect } from "@wdio/globals";

import { W } from "../support/data.mjs";
import {
  button,
  expectContractKept,
  goTo,
  heading,
  importFile,
  LONG,
  signInAndWaitForHome,
  stubState,
  textOnScreen,
} from "../support/ui.mjs";

const FILE_NAME = path.basename(importFile());

describe("importing a PDF", () => {
  before(async () => {
    await signInAndWaitForHome();
    await goTo(`/w/${W}/library`);
    await heading("Library").waitForDisplayed({ timeout: LONG });
  });

  it("uploads the chosen file", async () => {
    await button("Choose files").click();
    await textOnScreen(FILE_NAME).waitForDisplayed({ timeout: LONG });

    const { uploads } = await stubState();
    const sent = readFileSync(importFile());
    expect(uploads).toEqual([
      {
        name: FILE_NAME,
        size: sent.length,
        sha256: createHash("sha256").update(sent).digest("hex"),
        contentType: "application/pdf",
      },
    ]);
  });

  it("follows ingestion until the paper is ready", async () => {
    const upload = $(
      `//ul[@aria-label="Uploads in this session"]/li[contains(normalize-space(.), "${FILE_NAME}")]`,
    );
    await upload.waitForDisplayed({ timeout: LONG });
    await browser.waitUntil(async () => (await upload.getText()).includes("Completed"), {
      timeout: LONG,
      timeoutMsg: "the upload never showed ingestion as completed",
    });
    expect(await upload.getText()).toContain("Open paper");
    await expectContractKept();
  });
});
