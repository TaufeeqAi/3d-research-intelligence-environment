/**
 * The WebDriver server for a session. Linux: tauri-driver, which launches the app through
 * WebKitWebDriver. Windows: msedgedriver alone, attaching to the app the test started with its
 * DevTools port open (support/app.mjs); msedgedriver's own launch cannot open that port on
 * GitHub's Windows runners, and tauri-driver adds nothing to an attached session.
 */

import process from "node:process";
import { spawn } from "node:child_process";
import { createWriteStream } from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";

export const DRIVER_PORT = 4444;
const NATIVE_PORT = 4445;

function driverBinary() {
  if (process.env.TAURI_DRIVER) return process.env.TAURI_DRIVER;
  const suffix = process.platform === "win32" ? ".exe" : "";
  const cargoHome = process.env.CARGO_HOME ?? path.join(os.homedir(), ".cargo");
  return path.join(cargoHome, "bin", `tauri-driver${suffix}`);
}

function portOpen(port) {
  return new Promise((resolve) => {
    const socket = net.connect({ host: "127.0.0.1", port });
    socket.once("connect", () => {
      socket.destroy();
      resolve(true);
    });
    socket.once("error", () => resolve(false));
  });
}

async function waitForPort(name, port, timeoutMs, child) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (child.exitCode !== null) {
      throw new Error(`${name} exited with code ${child.exitCode} before it was ready`);
    }
    if (await portOpen(port)) return;
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  throw new Error(`${name} did not listen on port ${port} within ${timeoutMs} ms`);
}

/**
 * Windows: msedgedriver matching the installed WebView2 runtime (MSEDGEDRIVER, else the one on
 * PATH), with its own log next to the session's.
 */
function edgeDriver(logFile) {
  const binary = process.env.MSEDGEDRIVER ?? "msedgedriver.exe";
  const args = [
    `--port=${DRIVER_PORT}`,
    `--log-path=${logFile.replace(/\.log$/, ".edgedriver.log")}`,
    "--log-level=INFO",
  ];
  return { name: "msedgedriver", binary, args };
}

/** Linux: tauri-driver, which launches the app with the environment it is given. */
function tauriDriver() {
  const args = ["--port", String(DRIVER_PORT), "--native-port", String(NATIVE_PORT)];
  // A WebKitWebDriver that is not on PATH.
  if (process.env.TAURI_NATIVE_DRIVER) {
    args.push("--native-driver", process.env.TAURI_NATIVE_DRIVER);
  }
  return { name: "tauri-driver", binary: driverBinary(), args };
}

/**
 * Starts the session's WebDriver server with the environment the app should run with (on
 * Linux the app inherits it through the driver). Resolves once it accepts connections.
 */
export async function startDriver({ env, logFile }) {
  const { name, binary, args } = process.platform === "win32" ? edgeDriver(logFile) : tauriDriver();
  const child = spawn(binary, args, { env, stdio: ["ignore", "pipe", "pipe"] });
  const log = createWriteStream(logFile, { flags: "a" });
  child.stdout.pipe(log);
  child.stderr.pipe(log);
  child.once("error", (error) => log.write(`${name} could not start: ${error.message}\n`));
  await waitForPort(name, DRIVER_PORT, 20_000, child);
  return {
    stop: () =>
      new Promise((resolve) => {
        if (child.exitCode !== null) {
          log.end(resolve);
          return;
        }
        child.once("exit", () => log.end(resolve));
        child.kill();
      }),
  };
}
