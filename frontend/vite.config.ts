import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";


// https://vitejs.dev
export default defineConfig({
  build: { copyPublicDir: false },
  plugins: [react()],

  // Vite options tailored for Tauri development
  clearScreen: false,
  server: {
    port: 1420,
    strictPort: true,
    watch: {
      // Prevent Vite from watching Rust's build directory and locking .exe files on Windows
      ignored: ["**/src-tauri/**", "**/target/**"],
    },
  },
});
