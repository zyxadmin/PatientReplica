import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: '.',
  fullyParallel: true,
  workers: 3,
  reporter: 'list',
  use: {
    baseURL: 'http://127.0.0.1:5178',
    channel: 'msedge',
    serviceWorkers: 'block',
    trace: 'off',
  },
})
