import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Careers web app: dev server proxies the intake API to the local Python service
// (scripts/careers/intake_server.py, default http://127.0.0.1:8795).
export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 8800,
    proxy: {
      '/api': {
        target: process.env.CAREERS_API_ORIGIN || 'http://127.0.0.1:8795',
        changeOrigin: false,
      },
    },
  },
  build: { outDir: 'dist', sourcemap: false },
})
