import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 产物直接写进服务端的静态目录：`server/web/spa/`。
// 这样部署只有一步（重启服务），不用再记得「把 dist 拷过去」。
// 本地开发时 /api 与 /app 反代到真服务器，登录 Cookie 也能一起带过来。
const TARGET = process.env.RC_API_TARGET || "https://39.106.174.153:8443";

export default defineConfig({
  base: "/next/",
  plugins: [react()],
  build: {
    outDir: "../server/web/spa",
    emptyOutDir: true,
    sourcemap: false,
    target: "es2020",
    // 一个入口一个包就够：拆包会让弱网下多一次往返，首屏反而更慢。
    rollupOptions: {
      output: {
        entryFileNames: "assets/[name]-[hash].js",
        chunkFileNames: "assets/[name]-[hash].js",
        assetFileNames: "assets/[name]-[hash][extname]",
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": { target: TARGET, changeOrigin: true, secure: false },
      "/app": { target: TARGET, changeOrigin: true, secure: false },
    },
  },
});
