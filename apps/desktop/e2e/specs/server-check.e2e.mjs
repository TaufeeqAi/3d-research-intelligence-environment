// Before anything else the app checks the server it is set to (desktop.md §1): it refuses a
// server whose API version it does not speak, and one that needs a newer app, says why, and
// offers an update check or another server. A server that does not answer can be retried.

/* global describe, it */

import { $, browser, expect } from "@wdio/globals";

import { APP_VERSION } from "../support/app.mjs";
import {
  button,
  expectContractKept,
  heading,
  LONG,
  setStubVariant,
  stubUrl,
  textOnScreen,
} from "../support/ui.mjs";

describe("checking the server", () => {
  it("refuses a server whose API version this app does not speak", async () => {
    await heading("This server needs a different version of the app").waitForDisplayed({
      timeout: LONG,
    });
    await textOnScreen("uses API version").waitForDisplayed();
    const explanation = await textOnScreen("uses API version").getText();
    expect(explanation).toContain(stubUrl());
    expect(explanation).toContain("API version 2");
    await button("Check for updates").waitForDisplayed();
  });

  it("offers another server, with the current one filled in", async () => {
    await button("Change server").click();
    await heading("Connect to a server").waitForDisplayed();
    const input = $('input[name="server"]');
    expect(await input.getValue()).toBe(stubUrl());
    await button("Cancel").click();
    await heading("This server needs a different version of the app").waitForDisplayed();
  });

  it("asks for an update when the server needs a newer app", async () => {
    await setStubVariant("outdated");
    await browser.refresh();

    await heading("Update the app to connect").waitForDisplayed({ timeout: LONG });
    const explanation = await textOnScreen("needs version").getText();
    expect(explanation).toContain("needs version 99.0.0 or newer of the desktop app");
    expect(explanation).toContain(`This is version ${APP_VERSION}.`);
  });

  it("says when the server does not answer, and retries", async () => {
    await setStubVariant("down");
    await browser.refresh();

    await heading("Can't reach the server").waitForDisplayed({ timeout: LONG });
    await textOnScreen("answered with status 503").waitForDisplayed();

    await setStubVariant("normal");
    await button("Retry").click();
    await heading("Sign in").waitForDisplayed({ timeout: LONG });
    await expectContractKept();
  });
});
