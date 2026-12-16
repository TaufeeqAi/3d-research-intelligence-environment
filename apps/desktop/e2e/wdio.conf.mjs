/**
 * End-to-end tests of the desktop app (ADR-029): WebdriverIO drives the real app against a
 * stub API that answers by the API contract. On Linux tauri-driver launches the app; on
 * Windows the test launches it with its DevTools port open and msedgedriver attaches to it.
 *
 *   pnpm --filter @research/desktop e2e:build   # debug build, web app embedded, e2e feature
 *   pnpm desktop:e2e                            # Linux: wrap in dbus-run-session and xvfb-run
 *
 * Each spec file gets its own app session with clean settings; SCENARIOS says whether the app
 * starts with a server stored and which kind of server the stub pretends to be.
 */

import process from "node:process";
import { copyFileSync, existsSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  appBinary,
  appDirs,
  ATTACHES_TO_APP,
  attachCapabilities,
  killApp,
  launchApp,
  LOG_FILE,
  LOGS_DIR,
  OUTPUT_DIR,
  resetAppDirs,
  writeServer,
} from "./support/app.mjs";
import { PAPER_PDF } from "./support/data.mjs";
import { DRIVER_PORT, startDriver } from "./support/driver.mjs";
import { startStubApi } from "./support/stub-api.mjs";

const SCENARIOS = {
  // First start: no server stored yet.
  "connect.e2e.mjs": { server: false, variant: "normal" },
  // The stub begins as a server with an API version this app does not speak.
  "server-check.e2e.mjs": { server: true, variant: "api2" },
};
const DEFAULT_SCENARIO = { server: true, variant: "normal" };

const IMPORT_FILE = path.join(OUTPUT_DIR, "fixtures", "desktop-import-sample.pdf");

let stub;
let driver;

function specName(specs) {
  return path.basename(fileURLToPath(specs[0]));
}

export const config = {
  runner: "local",
  hostname: "127.0.0.1",
  port: DRIVER_PORT,
  specs: ["./specs/*.e2e.mjs"],
  // One app at a time: sessions share the driver port and, on Windows, the app's folders.
  maxInstances: 1,
  capabilities: [{ "tauri:options": { application: appBinary() } }],
  logLevel: "warn",
  outputDir: path.join(OUTPUT_DIR, "wdio"),
  waitforTimeout: 20_000,
  connectionRetryTimeout: 120_000,
  connectionRetryCount: 1,
  framework: "mocha",
  reporters: ["spec"],
  mochaOpts: { ui: "bdd", timeout: 180_000 },

  /** Launcher: the fixture file and one stub API for the whole run. */
  onPrepare: async () => {
    if (!existsSync(appBinary())) {
      throw new Error(
        `No app at ${appBinary()}. Build it first: pnpm --filter @research/desktop e2e:build`,
      );
    }
    rmSync(OUTPUT_DIR, { recursive: true, force: true });
    mkdirSync(path.dirname(IMPORT_FILE), { recursive: true });
    mkdirSync(LOGS_DIR, { recursive: true });
    writeFileSync(IMPORT_FILE, PAPER_PDF);
    stub = await startStubApi({
      log: (line) => console.log(`[stub] ${line}`),
    });
    // Workers start after this and inherit it.
    process.env.E2E_STUB_URL = stub.url;
    process.env.RESEARCH_DESKTOP_E2E_PICK = IMPORT_FILE;
  },

  onComplete: async () => {
    await stub?.close();
  },

  /** Worker: clean app folders, the scenario's server, and a WebDriver server for the session. */
  beforeSession: async (_config, capabilities, specs) => {
    const name = specName(specs);
    const scenario = SCENARIOS[name] ?? DEFAULT_SCENARIO;
    const sessionRoot = path.join(OUTPUT_DIR, "sessions", name.replace(/\.e2e\.mjs$/, ""));
    process.env.E2E_SESSION_ROOT = sessionRoot;

    const response = await fetch(`${process.env.E2E_STUB_URL}/__stub/reset`, {
      method: "POST",
      body: JSON.stringify({ variant: scenario.variant }),
    });
    if (!response.ok) throw new Error(`the stub API could not be reset: ${response.status}`);

    const dirs = appDirs(sessionRoot);
    if (ATTACHES_TO_APP) killApp();
    resetAppDirs(dirs);
    if (scenario.server) writeServer(dirs, process.env.E2E_STUB_URL);

    driver = await startDriver({
      env: { ...process.env, ...dirs.env },
      logFile: path.join(LOGS_DIR, `${name}.driver.log`),
    });
    if (ATTACHES_TO_APP) {
      await launchApp();
      delete capabilities["tauri:options"];
      Object.assign(capabilities, attachCapabilities());
    }
  },

  afterSession: async (_config, _capabilities, specs) => {
    // An attached session leaves the app running.
    if (ATTACHES_TO_APP) killApp();
    await driver?.stop();
    const name = specName(specs);
    const dirs = appDirs(process.env.E2E_SESSION_ROOT);
    const log = path.join(dirs.logDir, LOG_FILE);
    if (existsSync(log)) copyFileSync(log, path.join(LOGS_DIR, `${name}.app.log`));
  },
};
