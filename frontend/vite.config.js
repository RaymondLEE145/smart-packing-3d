import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// 生产环境由 FastAPI 在根路径托管 frontend/dist，API 同源 /api。
// 本地开发时把 /api、/docs、/readme 等代理到后端 8000 端口。
const backend = 'http://127.0.0.1:8000';
const proxyTargets = ['/api', '/docs', '/redoc', '/openapi.json', '/readme', '/README.md'];

export default defineConfig({
  base: '/',
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: false,
    proxy: Object.fromEntries(
      proxyTargets.map((prefix) => [
        prefix,
        { target: backend, changeOrigin: true, ws: false },
      ]),
    ),
  },
  preview: {
    port: 4173,
    proxy: Object.fromEntries(
      proxyTargets.map((prefix) => [
        prefix,
        { target: backend, changeOrigin: true, ws: false },
      ]),
    ),
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    sourcemap: false,
    chunkSizeWarningLimit: 1600,
    rollupOptions: {
      output: {
        manualChunks: {
          three: ['three'],
        },
      },
    },
  },
});
