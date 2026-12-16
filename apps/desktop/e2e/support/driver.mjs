/**
 * tauri-driver, the WebDriver server that launches the desktop app through the platform's
 * native driver (WebKitWebDriver on Linux, msedgedriver on Windows).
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

async function waitForPort(port, timeoutMs, child) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (child.exitCode !== null) {
      throw new Error(`tauri-driver exited with code ${child.exitCode} before it was ready`);
    }
    if (await portOpen(port)) return;
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  throw new Error(`tauri-driver did not listen on port ${port} within ${timeoutMs} ms`);
}

/**
 * Starts tauri-driver with the environment the app should run with (the app inherits it
 * through the native driver). Resolves once it accepts connections.
 */
export async function startTauriDriver({ env, logFile }) {
  const args = ["--port", String(DRIVER_PORT), "--native-port", String(NATIVE_PORT)];
  // Windows: the msedgedriver that matches the installed WebView2 runtime.
  if (process.env.TAURI_NATIVE_DRIVER) {
    args.push("--native-driver", process.env.TAURI_NATIVE_DRIVER);
  }
  const child = spawn(driverBinary(), args, { env, stdio: ["ignore", "pipe", "pipe"] });
  const log = createWriteStream(logFile, { flags: "a" });
  child.stdout.pipe(log);
  child.stderr.pipe(log);
  child.once("error", (error) => log.write(`tauri-driver could not start: ${error.message}\n`));
  await waitForPort(DRIVER_PORT, 20_000, child);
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
