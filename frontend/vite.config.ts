import { existsSync, readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

const api = process.env.WINTERGRID_API ?? 'http://127.0.0.1:8000'

// The local preview sends the security policy of the hosted site.
const headersFile = fileURLToPath(new URL('../customHttp.yml', import.meta.url))
const csp = existsSync(headersFile) ? /Content-Security-Policy\s+value: "([^"]+)"/.exec(readFileSync(headersFile, 'utf8'))?.[1] : undefined

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  // The browser talks to one origin; local development needs no CORS setup.
  server: { port: 5173, proxy: { '/api': api } },
  preview: { port: 4173, proxy: { '/api': api }, headers: csp ? { 'Content-Security-Policy': csp } : {} },
  optimizeDeps: { exclude: ['maplibre-gl'] },
  define: { global: 'globalThis' }, // amazon-cognito-identity-js expects it
  build: { chunkSizeWarningLimit: 1100 },
  test: { environment: 'jsdom', globals: true, setupFiles: './tests/setup.ts', include: ['tests/**/*.test.{ts,tsx}'] },
})
