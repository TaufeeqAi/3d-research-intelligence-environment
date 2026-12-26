/**
 * A Chromium browser that is already installed (Chrome, Edge), driven over its debugging
 * protocol without a further dependency. For the checks of the built web app.
 */
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { mkdtemp, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

const INSTALLED = [
  process.env.BROWSER_PATH,
  "/usr/bin/google-chrome",
  "/usr/bin/chromium",
  "/usr/bin/chromium-browser",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
];

export const sleep = (milliseconds) => new Promise((resolve) => setTimeout(resolve, milliseconds));

export async function openBrowser() {
  const executable = INSTALLED.find((candidate) => candidate && existsSync(candidate));
  if (!executable) throw new Error("no Chrome, Chromium or Edge found; set BROWSER_PATH");
  const profile = await mkdtemp(path.join(os.tmpdir(), "research-web-check-"));
  const browser = spawn(executable, [
    "--headless=new",
    "--remote-debugging-port=0",
    `--user-data-dir=${profile}`,
    "--no-first-run",
    "--no-default-browser-check",
    "--window-size=1440,900",
    // The map needs WebGL, also on a machine without a graphics card.
    "--use-angle=swiftshader",
    "--enable-unsafe-swiftshader",
    "about:blank",
  ]);
  const address = await new Promise((resolve, reject) => {
    let text = "";
    browser.stderr.on("data", (part) => {
      text += part;
      const found = /DevTools listening on (ws:\S+)/.exec(text);
      if (found) resolve(found[1]);
    });
    browser.on("exit", (code) => reject(new Error(`the browser ended (${code}): ${text}`)));
  });

  const socket = new WebSocket(address);
  await new Promise((resolve, reject) => {
    socket.addEventListener("open", resolve);
    socket.addEventListener("error", reject);
  });
  let last = 0;
  const waiting = new Map();
  const listeners = [];
  socket.addEventListener("message", ({ data }) => {
    const message = JSON.parse(data);
    if (message.id === undefined) {
      for (const listener of listeners) listener(message);
      return;
    }
    const { resolve, reject } = waiting.get(message.id);
    waiting.delete(message.id);
    if (message.error) reject(new Error(`${message.error.message} ${message.error.data ?? ""}`));
    else resolve(message.result);
  });
  const command = (method, params = {}, sessionId = undefined) =>
    new Promise((resolve, reject) => {
      last += 1;
      waiting.set(last, { resolve, reject });
      socket.send(JSON.stringify({ id: last, method, params, sessionId }));
    });

  const { targetId } = await command("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await command("Target.attachToTarget", { targetId, flatten: true });
  /** A command to the page. */
  const page = (method, params) => command(method, params, sessionId);

  return {
    command,
    page,
    /** Events of the page and of its workers. */
    listen: (listener) => listeners.push(listener),
    async evaluate(expression) {
      const { result, exceptionDetails } = await page("Runtime.evaluate", {
        expression,
        awaitPromise: true,
        returnByValue: true,
      });
      if (exceptionDetails) throw new Error(exceptionDetails.exception?.description ?? "failed");
      return result.value;
    },
    async close() {
      const ended = new Promise((resolve) => browser.once("exit", resolve));
      await command("Browser.close").catch(() => browser.kill());
      await ended;
      socket.close();
      // The browser may hold a file of its profile for a moment longer.
      await rm(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 });
    },
  };
}
