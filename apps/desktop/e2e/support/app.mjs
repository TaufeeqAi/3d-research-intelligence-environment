/**
 * The desktop app under test: where its binary is, where it keeps its settings and logs on
 * each platform, and how to give every test session a clean start.
 */

import process from "node:process";
import { execFileSync, spawn } from "node:child_process";
import {
  createWriteStream,
  existsSync,
  mkdirSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const DESKTOP_DIR = fileURLToPath(new URL("../../", import.meta.url));
export const OUTPUT_DIR = path.join(DESKTOP_DIR, "e2e", ".output");
export const LOGS_DIR = path.join(OUTPUT_DIR, "logs");
export const LOG_FILE = "research-desktop.log";

/**
 * Windows: the loopback port where the test build's WebView2 opens its DevTools, for the
 * WebDriver to attach to (RESEARCH_DESKTOP_E2E_DEVTOOLS_PORT, read only by e2e builds).
 */
export const DEVTOOLS_PORT = 9222;
export const ATTACHES_TO_APP = process.platform === "win32";
const LAUNCH_TIMEOUT_MS = 60_000;

const tauriConfig = JSON.parse(
  readFileSync(path.join(DESKTOP_DIR, "src-tauri", "tauri.conf.json"), "utf8"),
);
export const IDENTIFIER = tauriConfig.identifier;
export const APP_VERSION = tauriConfig.version;

const EXECUTABLE = process.platform === "win32" ? "research-desktop.exe" : "research-desktop";

/** The debug build with the web app embedded (`pnpm --filter @research/desktop e2e:build`). */
export function appBinary() {
  return (
    process.env.RESEARCH_DESKTOP_E2E_APP ??
    path.join(DESKTOP_DIR, "src-tauri", "target", "debug", EXECUTABLE)
  );
}

/**
 * The app's directories for one session. On Linux they live under the session's own XDG
 * folders, so nothing leaks between sessions; Windows and macOS resolve them from the
 * account's fixed folders, which are wiped before each session instead.
 */
export function appDirs(sessionRoot) {
  if (process.platform === "linux") {
    const config = path.join(sessionRoot, "config");
    const data = path.join(sessionRoot, "data");
    return {
      env: {
        XDG_CONFIG_HOME: config,
        XDG_DATA_HOME: data,
        XDG_CACHE_HOME: path.join(sessionRoot, "cache"),
        XDG_STATE_HOME: path.join(sessionRoot, "state"),
      },
      configDir: path.join(config, IDENTIFIER),
      logDir: path.join(data, IDENTIFIER, "logs"),
      owned: [sessionRoot],
    };
  }
  if (process.platform === "win32") {
    const roaming = process.env.APPDATA ?? path.join(os.homedir(), "AppData", "Roaming");
    const local = process.env.LOCALAPPDATA ?? path.join(os.homedir(), "AppData", "Local");
    return {
      env: {},
      configDir: path.join(roaming, IDENTIFIER),
      logDir: path.join(local, IDENTIFIER, "logs"),
      // The WebView2 profile (local storage included) lives in the local folder.
      owned: [path.join(roaming, IDENTIFIER), path.join(local, IDENTIFIER)],
    };
  }
  const library = path.join(os.homedir(), "Library");
  return {
    env: {},
    configDir: path.join(library, "Application Support", IDENTIFIER),
    logDir: path.join(library, "Logs", IDENTIFIER),
    owned: [
      path.join(library, "Application Support", IDENTIFIER),
      path.join(library, "Logs", IDENTIFIER),
      path.join(library, "WebKit", IDENTIFIER),
    ],
  };
}

/** Removes everything the app kept from earlier sessions. */
export function resetAppDirs(dirs) {
  for (const folder of dirs.owned) {
    // WebView2 lets go of its profile a moment after the app has stopped.
    rmSync(folder, { recursive: true, force: true, maxRetries: 20, retryDelay: 250 });
  }
  mkdirSync(dirs.configDir, { recursive: true });
}

/** Stores the server as the app itself does (server.json in its configuration folder). */
export function writeServer(dirs, origin) {
  mkdirSync(dirs.configDir, { recursive: true });
  writeFileSync(path.join(dirs.configDir, "server.json"), `${JSON.stringify({ origin })}\n`);
}

export function readServer(dirs) {
  const file = path.join(dirs.configDir, "server.json");
  if (!existsSync(file)) return null;
  try {
    return JSON.parse(readFileSync(file, "utf8"));
  } catch {
    return null;
  }
}

export function readAppLog(dirs) {
  const file = path.join(dirs.logDir, LOG_FILE);
  return existsSync(file) ? readFileSync(file, "utf8") : null;
}

/**
 * Stops every running copy of the app. Needed after the app restarts itself (a new server
 * address): the copy it started is not the one the WebDriver session launched, and as the
 * single running instance it would swallow the next launch.
 */
export function killApp() {
  try {
    if (process.platform === "win32") {
      execFileSync("taskkill", ["/F", "/T", "/IM", EXECUTABLE], { stdio: "ignore" });
    } else {
      execFileSync("pkill", ["-f", appBinary()], { stdio: "ignore" });
    }
  } catch {
    // Nothing was running.
  }
}

async function devtoolsAnswer() {
  try {
    const response = await fetch(`http://127.0.0.1:${DEVTOOLS_PORT}/json/version`, {
      signal: AbortSignal.timeout(2_000),
    });
    return response.ok;
  } catch {
    return false;
  }
}

/**
 * Windows: starts the app with its DevTools port open and resolves once WebView2 answers on
 * it, so the WebDriver session can attach. The app's output goes to the session's log. It
 * inherits this process's environment, the stub's address and the import file included.
 */
export async function launchApp() {
  killApp();
  // The port belongs to WebView2's browser process, which may outlive a stopped app briefly;
  // attaching to that copy would test the wrong app.
  const closing = Date.now() + 15_000;
  while ((await devtoolsAnswer()) && Date.now() < closing) {
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  if (await devtoolsAnswer()) {
    throw new Error(`port ${DEVTOOLS_PORT} still answers after every copy of the app was stopped`);
  }
  const session = path.basename(process.env.E2E_SESSION_ROOT ?? "session");
  mkdirSync(LOGS_DIR, { recursive: true });
  const log = createWriteStream(path.join(LOGS_DIR, `${session}.app.out.log`), { flags: "a" });
  const app = spawn(appBinary(), [], {
    env: { ...process.env, RESEARCH_DESKTOP_E2E_DEVTOOLS_PORT: String(DEVTOOLS_PORT) },
    stdio: ["ignore", "pipe", "pipe"],
  });
  app.stdout.pipe(log);
  app.stderr.pipe(log);
  app.once("error", (error) => log.write(`the app could not start: ${error.message}\n`));

  const deadline = Date.now() + LAUNCH_TIMEOUT_MS;
  while (Date.now() < deadline) {
    if (app.exitCode !== null) {
      throw new Error(`the app exited with code ${app.exitCode} before its DevTools port opened`);
    }
    if (await devtoolsAnswer()) return;
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error(
    `the app's DevTools port ${DEVTOOLS_PORT} did not answer within ${LAUNCH_TIMEOUT_MS / 1000} s`,
  );
}

/**
 * What a session needs to attach to the app launchApp started. Classic WebDriver, as on
 * Linux: WebdriverIO would otherwise ask for BiDi once a browser is named.
 */
export function attachCapabilities() {
  return {
    browserName: "webview2",
    "ms:edgeOptions": { debuggerAddress: `127.0.0.1:${DEVTOOLS_PORT}` },
    "wdio:enforceWebDriverClassic": true,
  };
}

/**
 * Stops every copy of the app and opens it again in a new WebDriver session, as a person
 * opening it later would. On Windows the test starts the app; elsewhere the session does.
 */
export async function reopenApp(browser) {
  killApp();
  if (ATTACHES_TO_APP) await launchApp();
  await browser.reloadSession();
}
