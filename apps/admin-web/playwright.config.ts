import { defineConfig } from '@playwright/test'

const baseURL = 'http://127.0.0.1:5178'
export default defineConfig({
  testDir: './tests/e2e',
  use: { baseURL, channel: process.env.PW_CHANNEL, trace: 'retain-on-failure' },
  webServer: { command: 'pnpm dev --host 127.0.0.1 --port 5178 --strictPort', url: baseURL },
})
