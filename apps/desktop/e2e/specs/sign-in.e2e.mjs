// Signing in to a server that uses the development sign-in: an unknown user is told so, a
// registered one reaches their workspaces, and every request goes straight from the app's
// webview to the one server it is set to.

/* global describe, it */

import { expect } from "@wdio/globals";

import {
  DESKTOP_ORIGINS,
  expectContractKept,
  LONG,
  signIn,
  stubState,
  textOnScreen,
} from "../support/ui.mjs";

describe("signing in", () => {
  it("tells an unknown user that they are not registered", async () => {
    await signIn("someone-else");
    await textOnScreen("No active user is registered with the subject").waitForDisplayed({
      timeout: LONG,
    });
  });

  it("brings a registered user to their workspaces", async () => {
    await signIn();
    await textOnScreen("World models").waitForDisplayed({ timeout: LONG });
  });

  it("sends the signed-in user's requests from the app to the server", async () => {
    const { calls } = await stubState();
    const signedIn = calls.filter((call) => call.path !== "/api/v1/meta");

    expect(
      signedIn.some((call) => call.path === "/api/v1/me" && call.subject === "researcher"),
    ).toBe(true);
    expect(signedIn.some((call) => call.path === "/api/v1/workspaces")).toBe(true);
    // The webview called the server itself, from the app's own origin.
    for (const call of calls) expect(DESKTOP_ORIGINS).toContain(call.origin);
    await expectContractKept();
  });
});
