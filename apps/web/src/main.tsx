import "@fontsource-variable/inter";
import "./styles.css";

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { Root } from "./Root";

const root = document.getElementById("root");
if (!root) throw new Error("Missing #root element");

createRoot(root).render(
  <StrictMode>
    <Root
      desktop={import.meta.env.MODE === "desktop"}
      apiBaseUrl={import.meta.env.VITE_API_BASE_URL ?? ""}
    />
  </StrictMode>,
);
