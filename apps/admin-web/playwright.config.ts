import { defineConfig } from '@playwright/test'

const baseURL = 'http://127.0.0.1:5178'
export default defineConfig({
  testDir: './tests/e2e',
  use: { baseURL, channel: process.env.PW_CHANNEL, trace: 'retain-on-failure' },
  webServer: {
    command: 'pnpm dev --host 127.0.0.1 --port 5178 --strictPort',
    url: baseURL,
    // 仅此测试进程开放第四片，全部业务请求由浏览器夹具接管。
    env: {
      ADMIN_API_TARGET: 'http://127.0.0.1:1',
      VITE_ODS_RETRY_FAILED_ROWS: 'true',
      VITE_ODS_RESCAN: 'true',
    },
  },
})
