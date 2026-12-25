import type { Page } from '@playwright/test'
import { checkStorage, expect, failure } from './auth-api'
import { btn, ok } from './directory-api'
import {
  gate,
  initial,
  openSource,
  other,
  row,
  sourcePath,
  success,
  test,
  type Result,
} from './literature-source-api'

const connect = (page: Page) => btn(row(page), '测试连接')
const enable = (page: Page) => btn(row(page), '启用')
const probe = { kind: 'test', body: { version: 7 } } as const
const start = { kind: 'status', body: { version: 7, enabled: true } } as const
const failed: Result = {
  success: false,
  elapsed_ms: 41,
  tested_at: '2026-02-04T05:06:07Z',
  expires_at: null,
}

test('停用源测试只发版本，耗时与有效期可见，启用须另行确认，只有测试使用 25 秒', async ({
  page,
  source,
}) => {
  // 观察 Axios 实际发出的 XHR，不替换发送结果。仅记录同源数据源操作的超时。
  await page.addInitScript(() => {
    const originalOpen = XMLHttpRequest.prototype.open
    const send = XMLHttpRequest.prototype.send
    const paths = new WeakMap<XMLHttpRequest, string>()
    const observed: [string, number][] = []
    Reflect.set(window, 'sourceTimeouts', observed)
    XMLHttpRequest.prototype.open = new Proxy(originalOpen, {
      apply(target, xhr: XMLHttpRequest, args) {
        paths.set(xhr, new URL(args[1], location.href).pathname)
        return Reflect.apply(target, xhr, args)
      },
    })
    XMLHttpRequest.prototype.send = function (body) {
      const path = paths.get(this)
      if (path?.startsWith('/api/v1/literature-sources')) observed.push([path, this.timeout])
      return send.call(this, body)
    }
  })
  source.current.config.api_base_url = other
  await openSource(page)
  await expect(enable(page)).toBeDisabled()
  const delay = gate()
  source.next(probe, async (r) => {
    await delay.pending
    const result = success()
    source.current = { ...source.current, test_state: 'success', last_test: result }
    return ok(r, result)
  })
  try {
    await connect(page).click()
    await expect.poll(() => source.writes.length).toBe(1)
    await expect(connect(page)).toBeDisabled()
    await expect(enable(page)).toBeDisabled()
    await connect(page).dispatchEvent('click')
  } finally {
    delay.release()
  }
  await expect(row(page)).toContainText(/测试成功|连接成功/)
  await expect(row(page)).toContainText(/317\s*(毫秒|ms)/i)
  await expect(row(page)).toContainText(/有效(至|期).*\d{2}:\d{2}/)
  await expect(row(page)).toContainText('已停用')
  await expect(enable(page)).toBeEnabled()
  await enable(page).click()
  const confirm = page.getByRole('dialog', { name: /启用/ })
  await expect(confirm).toContainText('mirror.example.org/epmc/v2')
  await expect(confirm).toContainText(/兼容.*Europe PMC|Europe PMC.*兼容/)
  await btn(confirm, '取消').click()
  expect(source.writes).toHaveLength(1)
  await enable(page).click()
  source.next(start, (r) => {
    source.current = { ...initial, config: source.current.config, enabled: true, version: 8 }
    return ok(r, source.current)
  })
  await btn(confirm, '确认启用').click()
  await expect(row(page)).toContainText('已启用')
  await expect(btn(row(page), '停用')).toBeEnabled()
  expect(source.writes).toHaveLength(2)
  const timeouts: [string, number][] = await page.evaluate(() =>
    Reflect.get(window, 'sourceTimeouts'),
  )
  expect(timeouts.map(([path]) => path)).toEqual(
    expect.arrayContaining([
      '/api/v1/literature-sources',
      '/api/v1/literature-sources/9007199254740995/test',
      '/api/v1/literature-sources/9007199254740995/status',
    ]),
  )
  for (const [path, ms] of timeouts) expect(ms, path).toBe(path.endsWith('/test') ? 25000 : 10000)
  await checkStorage(page, other, initial.config.remark)
})

test('已启用且记录不可用仍能停用，取消不写，确认后版本更新', async ({ page, source }) => {
  source.current = { ...initial, enabled: true, test_state: 'unavailable' }
  await openSource(page)
  await expect(row(page)).toContainText(/不可用|无法读取/)
  const stop = btn(row(page), '停用')
  await stop.click()
  const confirm = page.getByRole('dialog', { name: /停用/ })
  await expect(confirm).toContainText('Europe PMC')
  await expect(confirm).toContainText(/检索|查询/)
  await btn(confirm, '取消').click()
  expect(source.writes).toEqual([])
  await stop.click()
  source.next({ kind: 'status', body: { version: 7, enabled: false } }, (r) => {
    source.current = { ...initial, version: 8 }
    return ok(r, source.current)
  })
  await btn(confirm, '确认停用').click()
  await expect(row(page)).toContainText('已停用')
  await expect(connect(page)).toBeEnabled()
  await expect(enable(page)).toBeDisabled()
  expect(source.writes).toHaveLength(1)
})

test('打开确认后跨过服务端截止时间，取消旧启用依据，未发启用请求', async ({ page, source }) => {
  const now = Date.now()
  await page.clock.install({ time: new Date(now) })
  // 打开页面时记录已经使用了 14 分钟，不能从进入页面重新计算 15 分钟。
  source.current = { ...initial, test_state: 'success', last_test: success(now - 840000) }
  await openSource(page)
  await expect(enable(page)).toBeEnabled()
  await enable(page).click()
  const confirm = page.getByRole('dialog', { name: /启用/ })
  await expect(confirm).toBeVisible()
  await page.clock.fastForward(61000)
  await expect(page.getByRole('main')).toContainText(/已过期|已失效/)
  await expect(enable(page)).toBeDisabled()
  await expect(confirm.locator('button:enabled').filter({ hasText: '确认启用' })).toHaveCount(0)
  expect(source.writes).toEqual([])
})

test('启用的服务端复核拒绝旧成功，提示重测并刷新，无自动重试', async ({ page, source }) => {
  source.current = { ...initial, test_state: 'success', last_test: success() }
  await openSource(page)
  await enable(page).click()
  source.next(start, (r) => {
    source.current = { ...initial }
    return failure(r, 409, 'TEST_REQUIRED')
  })
  await btn(page.getByRole('dialog'), '确认启用').click()
  await expect(page.getByText(/重新测试|请先测试/).first()).toBeVisible()
  await expect.poll(() => source.reads).toBe(2)
  await expect(enable(page)).toBeDisabled()
  await expect(row(page)).toContainText('已停用')
  expect(source.writes).toHaveLength(1)
})

test('并发测试被替代后刷新为待定，刷新为失败也不可使用旧成功', async ({ page, source }) => {
  source.current = { ...initial, test_state: 'success', last_test: success() }
  await openSource(page)
  await expect(enable(page)).toBeEnabled()
  const delay = gate()
  source.next(probe, async (r) => {
    await delay.pending
    source.current = { ...initial, test_state: 'pending' }
    return failure(r, 409, 'TEST_SUPERSEDED')
  })
  try {
    await connect(page).click()
    await expect.poll(() => source.writes.length).toBe(1)
    await expect(enable(page)).toBeDisabled()
  } finally {
    delay.release()
  }
  await expect.poll(() => source.reads).toBe(2)
  await expect(row(page)).toContainText(/测试中|待定|正在测试/)
  await expect(enable(page)).toBeDisabled()
  source.current = { ...initial, test_state: 'failed', last_test: failed }
  await btn(page.getByRole('main'), '刷新').click()
  await expect(row(page)).toContainText(/测试失败|连接失败/)
  await expect(enable(page)).toBeDisabled()
  expect(source.writes).toHaveLength(1)
})

test('启停遇版本冲突只重读新接收方，不对新版本重放', async ({ page, source }) => {
  source.current = { ...initial, test_state: 'success', last_test: success() }
  await openSource(page)
  await enable(page).click()
  source.next(start, (r) => {
    source.current = { ...initial, version: 8, config: { ...initial.config, api_base_url: other } }
    return failure(r, 409, 'VERSION_CONFLICT')
  })
  await btn(page.getByRole('dialog'), '确认启用').click()
  await expect(page.getByText(/冲突|已变化|已更新/).first()).toBeVisible()
  await expect(row(page)).toContainText('mirror.example.org')
  await expect(row(page)).toContainText('已停用')
  await expect(enable(page)).toBeDisabled()
  expect(source.reads).toBe(2)
  expect(source.writes).toHaveLength(1)
})

for (const [status, code, message] of [
  [502, 'SOURCE_BAD_RESPONSE', /来源.*(异常|无效|过大)|无效.*响应/],
  [503, 'SOURCE_EGRESS_DISABLED', /出口.*(?:未确认|未验证|未启用|不可用)|尚未确认.*出口/],
  [503, 'SOURCE_STATE_UNAVAILABLE', /(?:限频|测试记录)(?:服务)?(?:暂时|暂)?不可用/],
  [504, 'SOURCE_TIMEOUT', /(?:连接|请求|测试)(?:已)?超时/],
] as const) {
  test('新测试失败撤销启用依据，提示安全原因 ' + code, async ({ page, source }) => {
    source.current = { ...initial, test_state: 'success', last_test: success() }
    await openSource(page)
    await expect(enable(page)).toBeEnabled()
    await expect(row(page)).toContainText(/测试成功|连接成功/)
    const notice = page.getByRole('alert').filter({ hasText: message })
    await expect(notice).toHaveCount(0)
    const delay = gate()
    source.next(probe, async (r) => {
      await delay.pending
      source.current = { ...initial, test_state: 'failed', last_test: failed }
      return failure(r, status, code)
    })
    try {
      await connect(page).click()
      await expect.poll(() => source.writes.length).toBe(1)
      await expect(notice).toHaveCount(0)
    } finally {
      delay.release()
    }
    await expect(notice).toBeVisible()
    await expect(notice).toContainText(message, { useInnerText: true })
    await expect(page.locator('body')).not.toContainText('private-server-detail')
    await expect(enable(page)).toBeDisabled()
    await expect(row(page)).not.toContainText(/测试成功|连接成功/)
    expect(source.writes).toHaveLength(1)
  })
}

test('429 按非默认 Retry-After 冷却，期满不会自动重测', async ({ page, source }) => {
  await page.clock.install()
  await openSource(page)
  source.next(probe, (r) =>
    r.fulfill({
      status: 429,
      headers: { 'Retry-After': '47' },
      json: {
        code: 'SOURCE_RATE_LIMITED',
        message: 'private-server-detail',
        data: null,
        request_id: 'rl_47',
      },
    }),
  )
  await connect(page).click()
  await expect(page.getByRole('main')).toContainText(/4[67]\s*秒/)
  await expect(connect(page)).toBeDisabled()
  await page.clock.fastForward(31000)
  await expect(connect(page)).toBeDisabled()
  await page.clock.fastForward(17000)
  await expect(connect(page)).toBeEnabled()
  expect(source.writes).toHaveLength(1)
})

test('401 会话失效退出数据源页，配置与测试结果不残留', async ({ page, source }) => {
  await openSource(page)
  source.next(probe, (r) => failure(r, 401, 'AUTH_UNAUTHORIZED'))
  await connect(page).click()
  await expect(page).toHaveURL('/login')
  await expect(page.locator('body')).not.toContainText(/Europe PMC|private-server-detail|测试成功/)
  await checkStorage(page, initial.config.remark, initial.config.api_base_url)
  expect(source.writes).toHaveLength(1)
})

test('拒绝的写操作不能重放，也不能在页面发布成功状态', async ({ page, api, source }) => {
  source.current = { ...initial, enabled: true }
  await openSource(page)
  await btn(row(page), '停用').click()
  api.reply.set('GET /api/v1/admin-users/me/permissions', (r) =>
    ok(r, { is_admin: false, permissions: ['literature_sources.view'] }),
  )
  source.next({ kind: 'status', body: { version: 7, enabled: false } }, (r) =>
    failure(r, 403, 'AUTH_FORBIDDEN'),
  )
  await btn(page.getByRole('dialog'), '确认停用').click()
  await expect.poll(() => api.count('GET /api/v1/admin-users/me/permissions')).toBe(2)
  await expect(btn(row(page), '停用')).toHaveCount(0)
  await expect(row(page)).toContainText('已启用')
  await expect(page.locator('body')).not.toContainText('停用成功')
  expect(source.writes).toHaveLength(1)
})

test('只有成功标志却无当前证明，不能启用', async ({ page, source }) => {
  source.current = { ...initial, test_state: 'success', last_test: null }
  await page.goto(sourcePath)
  const main = page.getByRole('main')
  await expect(main).toContainText(/异常|无效|不可用|重新测试|未测试/)
  await expect(main.locator('button:enabled').filter({ hasText: '启用' })).toHaveCount(0)
  expect(source.writes).toEqual([])
})

test('已有错误官网不可点击，仍能修复或停用', async ({ page, source }) => {
  source.current = {
    ...initial,
    enabled: true,
    config: { ...initial.config, website: 'javascript:void(0)' },
  }
  await openSource(page)
  await expect(page.locator('a[href^="javascript:"]')).toHaveCount(0)
  await expect(btn(row(page), '停用')).toBeEnabled()
  await btn(row(page), '编辑').click()
  const d = page.getByRole('dialog', { name: '编辑数据源' })
  await d.getByLabel('官网').fill(initial.config.website)
  source.next(
    { kind: 'edit', body: { version: 7, config: { website: initial.config.website } } },
    (r) => {
      source.current = { ...initial, version: 8, enabled: true }
      return ok(r, source.current)
    },
  )
  await btn(d, '保存').click()
  await expect(row(page).getByRole('link', { name: /europepmc\.org/ })).toBeVisible()
  expect(source.writes).toHaveLength(1)
})

test('测试在途会话到期，迟到成功不得恢复页面或泄露结果', async ({ page, api, source }) => {
  const now = Date.now()
  await page.clock.install({ time: new Date(now) })
  api.identity.expires_at = new Date(now + 60000).toISOString()
  await openSource(page)
  const delay = gate()
  const done = gate()
  source.next(probe, async (r) => {
    try {
      await delay.pending
      await ok(r, success(now))
    } finally {
      done.release()
    }
  })
  try {
    await connect(page).click()
    await expect.poll(() => source.writes.length).toBe(1)
    await page.clock.fastForward(61000)
    await expect(page).toHaveURL('/login')
  } finally {
    delay.release()
  }
  await done.pending
  await expect(page.getByRole('button', { name: '立即登录', exact: true })).toBeVisible()
  await expect(page.locator('body')).not.toContainText(/Europe PMC|测试成功|连接成功/)
  await checkStorage(page, initial.config.remark, initial.config.api_base_url)
  expect(source.writes).toHaveLength(1)
})
