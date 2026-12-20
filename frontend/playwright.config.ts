import { defineConfig } from '@playwright/test'

/** Runs against the real local backend. Global setup starts an isolated, in-memory stack on its own ports. */
export default defineConfig({
  testDir: './e2e', timeout: 90_000, expect: { timeout: 20_000 }, workers: 1, fullyParallel: false, retries: 0,
  reporter: [['list']],
  use: { baseURL: process.env.E2E_URL ?? 'http://127.0.0.1:4180', channel: process.env.E2E_CHANNEL ?? 'chrome', viewport: { width: 1440, height: 900 }, screenshot: 'only-on-failure', trace: 'retain-on-failure', launchOptions: { args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'] } },
  webServer: process.env.E2E_URL ? undefined : { command: '../.venv/bin/python ../scripts/e2e_stack.py --port 4180', url: 'http://127.0.0.1:4180', timeout: 240_000, reuseExistingServer: false, gracefulShutdown: { signal: 'SIGTERM', timeout: 10_000 } },
})
