import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Port 5173 exactly: the API's CORS allows http://localhost:5173 (template.yaml AllowedOrigin).
export default defineConfig({ plugins: [react()], server: { port: 5173, strictPort: true } });
