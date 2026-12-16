import "@fontsource-variable/inter";
import "./styles.css";

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { isDesktopRuntime, type DesktopBridge } from "./desktop/bridge";
import { Root } from "./Root";

const root = document.getElementById("root");
if (!root) throw new Error("Missing #root element");
const container = root;

async function start() {
  const desktop = import.meta.env.MODE === "desktop";
  let bridge: DesktopBridge | null = null;
  if (isDesktopRuntime()) {
    // Only the desktop build reaches Tauri's API; the browser bundle never loads it.
    const { createTauriBridge } = await import("./desktop/tauri");
    bridge = await createTauriBridge();
  }
  createRoot(container).render(
    <StrictMode>
      <Root
        desktop={desktop}
        bridge={bridge}
        apiBaseUrl={bridge ? "" : (import.meta.env.VITE_API_BASE_URL ?? "")}
      />
    </StrictMode>,
  );
}

void start();
