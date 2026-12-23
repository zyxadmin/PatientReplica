import { expect, test as base, type Page, type Route, type Request } from '@playwright/test'
import type { components } from '../../src/types/generated/openapi'

export { expect }
export const loginImage = 'POST /api/v1/login-captchas'
export const signupImage = 'POST /api/v1/registration-captchas'
export const login = 'POST /api/v1/sessions'
export const current = 'GET /api/v1/sessions/current'
export const adminLeaves = [
  'medical_institutions.change_status',
  'medical_institutions.create',
  'medical_institutions.update',
  'medical_institutions.view',
  'ods.reprocess',
  'ods.upload',
  'ods.view',
  'ods.view_records',
  'ods.void',
]
export const logout = 'DELETE /api/v1/sessions/current'
export const create = 'POST /api/v1/admin-users'
export const change = 'PATCH /api/v1/admin-users/me/password'
export const png =
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='
export const initial = 'T5!wYt2aK4Jp9mFg3nQr'
const sampleIdentity = (): components['schemas']['Identity'] => ({
  id: '9007199254740993',
  real_name: '方宁',
  username: 'fang_ning',
  csrf_token: 'test-only-token-1',
  expires_at: new Date(Date.now() + 8 * 3600_000).toISOString(),
})
export function failure(route: Route, status: number, code: string) {
  return route.fulfill({
    status,
    headers: status === 429 ? { 'Retry-After': '30' } : {},
    json: {
      code,
      message: 'private-server-detail',
      data: null,
      request_id: 'failed_01',
    } satisfies components['schemas']['ErrorResponse'],
  })
}
function success(route: Route, status: number, data: unknown) {
  return route.fulfill({
    status,
    json: { code: 'SUCCESS', message: 'ok', data, request_id: 'ok_01' },
  })
}

export class AuthApi {
  signedIn = false
  identity = sampleIdentity()
  calls = new Map<string, Request[]>()
  lastImage = ''
  reply = new Map<string, (route: Route) => Promise<void>>()
  count(key: string) {
    return this.calls.get(key)?.length ?? 0
  }
  body(key: string): unknown {
    return this.calls.get(key)?.at(-1)?.postDataJSON()
  }
  failOnce(key: string, status: number, code: string) {
    this.reply.set(key, (r) => failure(r, status, code))
  }
  async handle(route: Route) {
    const request = route.request()
    const url = new URL(request.url())
    const key = request.method() + ' ' + url.pathname
    expect(url.origin).toBe('http://127.0.0.1:5178')
    if (['GET /api/v1/departments', 'GET /api/v1/roles'].includes(key)) {
      expect(this.signedIn).toBe(true)
      expect(request.headers().authorization).toBeUndefined()
      expect(request.headers()['x-csrf-token']).toBeUndefined()
      expect(request.postData()).toBeNull()
      const size = Number(url.searchParams.get('page_size'))
      expect([20, 100]).toContain(size)
      expect(Object.fromEntries(url.searchParams)).toEqual({ page: '1', page_size: String(size) })
      return success(route, 200, { page: 1, page_size: size, total: 0, items: [] })
    }
    if (key === 'GET /api/v1/operation-logs')
      expect(Object.fromEntries(url.searchParams)).toEqual({ page: '1', page_size: '10' })
    else expect(url.search).toBe('')
    const calls = this.calls.get(key) ?? []
    calls.push(request)
    this.calls.set(key, calls)
    const headers = request.headers()
    expect(headers.authorization).toBeUndefined()
    const needsCsrf = [signupImage, create, change, logout].includes(key)
    expect(headers['x-csrf-token']).toBe(needsCsrf ? this.identity.csrf_token : undefined)
    if (![create, change, login].includes(key)) expect(request.postData()).toBeNull()
    if (needsCsrf) expect(this.signedIn).toBe(true)
    const custom = this.reply.get(key)
    if (custom) {
      this.reply.delete(key)
      return custom(route)
    }
    switch (key) {
      case 'GET /api/v1/admin-users/me/permissions':
        expect(this.signedIn).toBe(true)
        return success(route, 200, {
          is_admin: true,
          permissions: adminLeaves,
        } satisfies components['schemas']['MyPermissions'])
      case 'GET /api/v1/operation-logs':
        return success(route, 200, {
          items: [],
          page: 1,
          page_size: 10,
          total: 0,
          snapshot_id: null,
        } satisfies components['schemas']['LogPage'])
      case 'GET /api/v1/operation-logs/definitions':
        return success(route, 200, [])
      case 'GET /api/v1/operation-logs/summary':
        return success(route, 200, {
          total: 0,
          success_count: 0,
          failure_count: 0,
          snapshot_id: null,
          top_modules: [],
          recent_operators: [],
          updated_at: '2026-12-18T00:00:00Z',
        } satisfies components['schemas']['LogSummary'])
      case 'GET /api/v1/health/live':
        return success(route, 200, { status: 'ok' })
      case 'GET /api/v1/health/ready':
        return success(route, 200, { status: 'ready', database: 'ok' })
      case current:
        return this.signedIn
          ? success(route, 200, this.identity)
          : failure(route, 401, 'AUTH_UNAUTHORIZED')
      case loginImage:
      case signupImage:
        this.lastImage = globalThis.crypto.randomUUID()
        return success(route, 201, {
          captcha_id: this.lastImage,
          image_base64: png,
          expires_in: 120,
        } satisfies components['schemas']['CaptchaImage'])
      case login:
        this.signedIn = true
        return success(route, 200, this.identity)
      case create:
        return success(route, 201, {
          id: '21',
          username: 'chenyu',
          initial_password: initial,
        } satisfies components['schemas']['CreatedUser'])
      case logout:
      case change:
        this.signedIn = false
        return route.fulfill({ status: 204 })
      default:
        throw new Error('未约定的请求 ' + key)
    }
  }
}

export const test = base.extend<{ api: AuthApi }>({
  api: [
    async ({ page }, use) => {
      const api = new AuthApi()
      await page.route(
        (url) =>
          url.pathname.startsWith('/api/') ||
          (url.origin !== 'http://127.0.0.1:5178' && /^https?:$/.test(url.protocol)),
        (r) => api.handle(r),
      )
      await use(api)
    },
    { auto: true },
  ],
})

export async function checkStorage(page: Page, ...secrets: string[]) {
  const storage = await page.evaluate(() =>
    JSON.stringify([localStorage, sessionStorage, location.href]),
  )
  for (const secret of secrets) expect(storage).not.toContain(secret)
}
