import "@fontsource-variable/schibsted-grotesk";
import "@fontsource/gloock";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { registerServiceWorker } from "./lib/pwa";
import { initTheme } from "./lib/theme";
import "./globals.css";

initTheme();
registerServiceWorker();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
