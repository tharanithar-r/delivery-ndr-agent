import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig(({ command }) => ({
  plugins: [react()],
  // The bundle is served by FastAPI from app/static/app, mounted at /app.
  // In dev the app sits at the server root instead, so /chat and / work as
  // plain paths and the pages can link to each other.
  base: command === 'build' ? '/app/' : '/',
  build: {
    outDir: '../app/static/app',
    emptyOutDir: true,
    // MUI plus its icons make one chunk a little over Vite's default warning.
    chunkSizeWarningLimit: 800,
  },
  server: {
    proxy: {
      '/api': 'http://127.0.0.1:8000',
      '/guardrails': 'http://127.0.0.1:8000',
    },
  },
}))
