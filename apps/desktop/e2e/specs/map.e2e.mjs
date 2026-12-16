// Opening the research map: the app loads the workspace's graph and draws it, in 3D where the
// webview has WebGL, otherwise as the table the map offers instead. Software rendering on a
// test machine may lack WebGL; either outcome is the app working as designed.

/* global describe, it, before */

import { browser, expect } from "@wdio/globals";

import { W } from "../support/data.mjs";
import { expectContractKept, goTo, LONG, signInAndWaitForHome, stubState } from "../support/ui.mjs";

const STAGE = '//div[@role="group"][starts-with(@aria-label, "Map.")]';
const NO_WEBGL = "This browser cannot draw the map in 3D";

describe("opening the research map", () => {
  before(async () => {
    await signInAndWaitForHome();
    await goTo(`/w/${W}/map`);
  });

  it("loads the workspace's graph", async () => {
    await browser.waitUntil(
      async () =>
        (await stubState()).calls.some(
          (call) => call.path === `/api/v1/workspaces/${W}/graph/scene`,
        ),
      { timeout: LONG, timeoutMsg: "the map never asked for the graph" },
    );
  });

  it("draws the map, or offers the table where WebGL is missing", async () => {
    const outcome = await browser.waitUntil(
      async () =>
        browser.execute(
          (stage, noWebgl) => {
            const canvas = document.evaluate(
              `${stage}//canvas`,
              document,
              null,
              XPathResult.FIRST_ORDERED_NODE_TYPE,
              null,
            ).singleNodeValue;
            if (canvas && canvas.clientWidth > 0 && canvas.clientHeight > 0) return "canvas";
            if (document.body.innerText.includes(noWebgl)) return "table";
            return false;
          },
          STAGE,
          NO_WEBGL,
        ),
      { timeout: LONG, timeoutMsg: "the map showed neither a drawing nor the table" },
    );
    console.log(`research map: ${outcome === "canvas" ? "drawn with WebGL" : "table (no WebGL)"}`);
    expect(["canvas", "table"]).toContain(outcome);
    expect(await browser.execute(() => document.body.innerText)).not.toContain(
      "could not be loaded",
    );
    await expectContractKept();
  });
});
