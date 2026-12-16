/**
 * The desktop app under test: where its binary is, where it keeps its settings and logs on
 * each platform, and how to give every test session a clean start.
 */

import process from "node:process";
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const DESKTOP_DIR = fileURLToPath(new URL("../../", import.meta.url));
export const OUTPUT_DIR = path.join(DESKTOP_DIR, "e2e", ".output");
export const LOG_FILE = "research-desktop.log";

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
  for (const folder of dirs.owned) rmSync(folder, { recursive: true, force: true });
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
