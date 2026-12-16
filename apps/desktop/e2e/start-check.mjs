/**
 * Starts the built desktop app, checks that it stays up and writes its log, then quits it.
 * For macOS, where no WebDriver exists for the system webview; it runs anywhere.
 *
 *   node apps/desktop/e2e/start-check.mjs      # after pnpm --filter @research/desktop e2e:build
 */

import process from "node:process";
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import path from "node:path";

import { appBinary, appDirs, OUTPUT_DIR, readAppLog, resetAppDirs } from "./support/app.mjs";

const STARTED = /started version \S+ on \S+ \(server: none\)/;
const TIMEOUT_MS = 60_000;

function fail(message) {
  console.error(`start check failed: ${message}`);
  process.exitCode = 1;
}

const binary = appBinary();
if (!existsSync(binary)) {
  fail(`no app at ${binary}; build it with pnpm --filter @research/desktop e2e:build`);
} else {
  const dirs = appDirs(path.join(OUTPUT_DIR, "sessions", "start-check"));
  resetAppDirs(dirs);
  const app = spawn(binary, [], { env: { ...process.env, ...dirs.env }, stdio: "inherit" });

  const deadline = Date.now() + TIMEOUT_MS;
  let log = null;
  while (Date.now() < deadline && app.exitCode === null) {
    log = readAppLog(dirs);
    if (log && STARTED.test(log)) break;
    await new Promise((resolve) => setTimeout(resolve, 250));
  }

  if (app.exitCode !== null) {
    fail(`the app exited with code ${app.exitCode} during start-up`);
  } else if (!log || !STARTED.test(log)) {
    fail(`the app did not log its start within ${TIMEOUT_MS / 1000} s (log: ${dirs.logDir})`);
  } else {
    // Still up a few seconds later: the window and the web app have loaded without a crash.
    await new Promise((resolve) => setTimeout(resolve, 5_000));
    if (app.exitCode !== null) {
      fail(`the app exited with code ${app.exitCode} after starting`);
    } else {
      console.log(`start check passed: ${STARTED.exec(log)[0]}`);
    }
  }

  if (app.exitCode === null) {
    const exited = new Promise((resolve) => app.once("exit", resolve));
    app.kill();
    await exited;
  }
}
