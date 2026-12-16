// First start: the app has no server yet. It refuses addresses that are not a server's
// origin or that would send data in the clear, stores a good one, restarts with it, and the
// restarted app opens on the server's sign-in page.

/* global describe, it */

import { $, browser, expect } from "@wdio/globals";

import { killApp, readServer } from "../support/app.mjs";
import {
  button,
  expectContractKept,
  heading,
  LONG,
  sessionDirs,
  stubUrl,
  textOnScreen,
} from "../support/ui.mjs";

async function serverInput() {
  const input = $('input[name="server"]');
  await input.waitForDisplayed({ timeout: LONG });
  return input;
}

async function tryAddress(address) {
  const input = await serverInput();
  await input.setValue(address);
  await button("Connect").click();
}

async function waitForStoredServer(timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const stored = readServer(sessionDirs());
    if (stored) return stored;
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  return null;
}

describe("connecting to a server", () => {
  it("asks for a server address on first start", async () => {
    await heading("Connect to a server").waitForDisplayed({ timeout: LONG });
    expect(readServer(sessionDirs())).toBeNull();
  });

  it("refuses an address that is not a server", async () => {
    await tryAddress("ftp://files.example.org");
    await textOnScreen("This is not a server address.").waitForDisplayed();
  });

  it("refuses plain http to another computer", async () => {
    await tryAddress("http://research.example.org");
    await textOnScreen("The address must start with https://.").waitForDisplayed();
  });

  it("refuses an address with a path", async () => {
    await tryAddress("https://research.example.org/api/v1");
    await textOnScreen("Enter only the server's address").waitForDisplayed();
    expect(readServer(sessionDirs())).toBeNull();
  });

  it("stores a server on this computer and restarts with it", async () => {
    // Typed without a scheme: the app adds http:// because the host is this computer.
    const typed = stubUrl().replace(/^http:\/\//, "");
    const input = await serverInput();
    await input.setValue(typed);
    // The app may restart while the click is still being answered.
    await button("Connect")
      .click()
      .catch(() => undefined);

    const stored = await waitForStoredServer(15_000);
    expect(stored).toEqual({ origin: stubUrl() });

    // The app restarted itself, outside this WebDriver session; stop that copy and start
    // the app again, as a person opening it later would.
    killApp();
    await browser.reloadSession();

    await heading("Sign in").waitForDisplayed({ timeout: LONG });
    await expectContractKept();
  });
});
