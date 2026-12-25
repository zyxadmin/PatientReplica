import type { Page, Route } from '@playwright/test'
import type { operations } from '../../src/types/generated/openapi'
import { expect, test as base } from './auth-api'
import { ok } from './directory-api'

type List =
  operations['list_literature_sources']['responses'][200]['content']['application/json']['data']
export type Source = List['items'][number]
export type Result =
  operations['test_literature_source']['responses'][200]['content']['application/json']['data']
type Write =
  | {
      kind: 'edit'
      body: operations['update_literature_source']['requestBody']['content']['application/json']
    }
  | {
      kind: 'test'
      body: operations['test_literature_source']['requestBody']['content']['application/json']
    }
  | {
      kind: 'status'
      body: operations['set_literature_source_status']['requestBody']['content']['application/json']
    }

const root = '/api/v1/literature-sources'
const id = '9007199254740995'
const target = root + '/' + id
export const sourcePath = '/knowledge/sources'
export const original = 'https://www.ebi.ac.uk/europepmc/webservices/rest'
export const other = 'https://mirror.example.org/epmc/v2'
export const initial: Source = {
  id,
  source_type: 'europe_pmc',
  version: 7,
  enabled: false,
  updated_by: null,
  created_at: '2026-01-02T03:04:05Z',
  updated_at: '2026-02-03T04:05:06Z',
  config: {
    name: 'Europe PMC',
    website: 'https://europepmc.org/',
    api_base_url: original,
    timeout_seconds: 10,
    requests_per_second: 1,
    remark: '仅用于隔离验证',
  },
  last_test: null,
  test_state: 'untested',
}

export function success(at = Date.now()): Result {
  return {
    success: true,
    elapsed_ms: 317,
    tested_at: new Date(at).toISOString(),
    expires_at: new Date(at + 900000).toISOString(),
  }
}

export function gate() {
  let release!: () => void
  const pending = new Promise<void>((resolve) => {
    release = resolve
  })
  return { pending, release }
}

export const row = (page: Page) => page.getByRole('row').filter({ hasText: 'Europe PMC' })

class SourceApi {
  current = structuredClone(initial)
  reads = 0
  writes: string[] = []
  readOnce?: (route: Route) => Promise<void>
  // 一个用户动作只放行一次。成功、错误和重读内容由各用例独立给定。
  private planned?: { request: Write; respond: (route: Route) => Promise<void> }

  next(request: Write, respond: (route: Route) => Promise<void>) {
    expect(this.planned).toBeUndefined()
    this.planned = { request, respond }
  }

  async handle(route: Route, csrf: string) {
    const req = route.request()
    const url = new URL(req.url())
    expect(url.origin).toBe('http://127.0.0.1:5178')
    expect(url.search).toBe('')
    const headers = req.headers()
    expect(headers.authorization).toBeUndefined()
    expect(Object.keys(headers).filter((key) => /^x-(ods|literature)-/.test(key))).toEqual([])
    if (req.method() === 'GET') {
      expect(url.pathname).toBe(root)
      expect(req.postData()).toBeNull()
      expect(headers['x-csrf-token']).toBeUndefined()
      this.reads++
      const override = this.readOnce
      this.readOnce = undefined
      return override ? override(route) : ok(route, { items: [this.current] } satisfies List)
    }
    const actual = req.method() + ' ' + url.pathname
    this.writes.push(actual)
    const plan = this.planned
    this.planned = undefined
    if (!plan) throw Error('未授权或重复的请求 ' + actual)
    const { kind, body } = plan.request
    expect(actual).toBe(
      {
        edit: 'PATCH ' + target,
        status: 'PATCH ' + target + '/status',
        test: 'POST ' + target + '/test',
      }[kind],
    )
    expect(headers['content-type']).toMatch(/^application\/json\b/)
    expect(headers['x-csrf-token']).toBe(csrf)
    expect(req.postDataJSON()).toEqual(body)
    await plan.respond(route)
  }
}

export const test = base.extend<{ source: SourceApi }>({
  source: async ({ page, api }, use) => {
    api.signedIn = true
    const source = new SourceApi()
    await page.route('**/api/v1/literature-sources**', (route) =>
      source.handle(route, api.identity.csrf_token),
    )
    await use(source)
  },
})

export async function openSource(page: Page) {
  await page.goto(sourcePath)
  await expect(
    page.getByRole('main').getByRole('heading', { name: '数据源管理', exact: true }),
  ).toBeVisible()
  await expect(row(page)).toHaveCount(1)
}
