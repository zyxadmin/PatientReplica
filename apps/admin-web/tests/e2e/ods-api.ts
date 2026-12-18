import { test as base, expect, failure } from './auth-api'
import { mockRead } from '../../src/api/ods/sample'
import type { Route } from '@playwright/test'
import type { Schema } from '../../src/api/ods/validate'
export { expect }
export const prefix = '/api/v1/ods'
export async function success(route: Route, data: unknown, status = 200) {
  await route.fulfill({
    status,
    json: { code: 'SUCCESS', message: 'ok', request_id: 'ods-test', data },
    headers: { 'Cache-Control': 'no-store', 'X-Request-ID': 'ods-test' },
  })
}
export const institution: Schema['InstitutionRow'] = {
  id: '101',
  institution_code: 'MI000001',
  institution_name: '澄川示范医院',
  institution_type: 1,
  status: 1,
  hospital_grade: null,
  province: null,
  city: null,
  contact_name: null,
  contact_phone: null,
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z',
}
export const test = base.extend<{ reads: URL[] }>({
  reads: [
    async ({ page, api }, use) => {
      api.signedIn = true
      const reads: URL[] = []
      await page.route('**/api/v1/medical-institutions?*', (route) =>
        success(route, { items: [institution], page: 1, page_size: 20, total: 1 }),
      )
      await page.route('**/api/v1/ods/**', async (route) => {
        const req = route.request(),
          target = new URL(req.url())
        expect(target.origin).toBe('http://127.0.0.1:5178')
        expect(req.method()).toBe('GET')
        expect(req.headers()['x-csrf-token']).toBeUndefined()
        reads.push(target)
        try {
          await success(route, mockRead(target))
        } catch {
          await failure(route, 404, 'NOT_FOUND')
        }
      })
      await use(reads)
    },
    { auto: true },
  ],
})
