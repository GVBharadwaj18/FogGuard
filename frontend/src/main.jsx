import React from "react";
import { createRoot } from "react-dom/client";
// Open-source fonts bundled into the build and served from our own CloudFront (no third-party font service).
import "@fontsource/big-shoulders-display/700";
import "@fontsource/big-shoulders-display/900";
import "@fontsource/atkinson-hyperlegible/400";
import "@fontsource/atkinson-hyperlegible/700";
import "@fontsource/ibm-plex-mono/400";
import "@fontsource/ibm-plex-mono/600";
import "./styles.css";
import App from "./App.jsx";

createRoot(document.getElementById("root")).render(<React.StrictMode><App /></React.StrictMode>);
