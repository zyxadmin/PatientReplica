import { defineConfig } from '@playwright/test'
import base from './playwright.config'

const preview = process.env.ODS5A_PREVIEW === '1'
const origin = 'http://127.0.0.1:5178'
export default defineConfig({
  testDir: './tests/ods5a',
  testMatch: preview ? 'preview.spec.ts' : /(void|conflicts|scope)\.spec\.ts$/,
  use: { ...base.use, baseURL: origin, trace: 'off' },
  webServer: {
    command: 'pnpm dev --host 127.0.0.1 --port 5178 --strictPort',
    url: origin,
    reuseExistingServer: false,
    env: {
      ADMIN_API_TARGET: 'http://127.0.0.1:1',
      VITE_API_BASE_URL: '/',
      VITE_ODS_MOCK: String(preview),
      VITE_ODS_MOCK_VOID: String(preview),
      VITE_ODS_VOID_FILE: String(!preview),
      VITE_ODS_VOID_BATCH: String(!preview),
      VITE_ODS_RESCAN: 'true',
      VITE_ODS_RETRY_FAILED_ROWS: 'true',
    },
  },
})
