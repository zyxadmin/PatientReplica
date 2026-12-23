import type { Locator, Page, Route } from '@playwright/test'
import { test, expect, failure, checkStorage } from './auth-api'
import type { components } from '../../src/types/generated/openapi'

test.use({ timezoneId: 'Asia/Shanghai' })
const root = '/api/v1/operation-logs'
const defs = [
  {
    module: 'admin_users',
    module_name: '管理员管理',
    action: 'admin_users.create',
    name: '创建管理员',
  },
  {
    module: 'admin_users',
    module_name: '管理员管理',
    action: 'admin_users.change_own_password',
    name: '修改本人密码',
  },
  { module: 'auth', module_name: '身份认证', action: 'auth.login', name: '登录' },
  { module: 'auth', module_name: '身份认证', action: 'auth.logout', name: '主动退出' },
] satisfies components['schemas']['OperationDefinition'][]
const first = {
  id: '9007199254740999',
  operator_id: '9007199254740993',
  operator_name: '方晓宁',
  created_at: '2026-12-18T06:32:05Z',
  ip_address: '2001:db8:1234:4567:1234:5678:1234:5678',
  module: 'admin_users',
  action: 'admin_users.create',
  success: true,
} satisfies components['schemas']['LogRow']
const summary = {
  total: 12856,
  success_count: 12840,
  failure_count: 16,
  updated_at: '2026-12-18T06:48:20Z',
  snapshot_id: first.id,
  top_modules: [
    { module: 'auth', module_name: '身份认证', count: 8620 },
    { module: 'admin_users', module_name: '管理员管理', count: 4236 },
  ],
  recent_operators: ['方晓宁', '陈晨', '李文静', '许平', '周明'].map((operator_name, i) => ({
    operator_name,
    operator_id: i ? String(i) : first.operator_id,
    count: 12 - i,
    last_operated_at: new Date(Date.parse(first.created_at) - i * 3600000).toISOString(),
  })),
} satisfies components['schemas']['LogSummary']
function ok(route: Route, data: unknown) {
  return route.fulfill({ json: { code: 'SUCCESS', message: 'ok', data, request_id: 'test_log' } })
}
async function mock(page: Page) {
  const lists: Record<string, string>[] = []
  const totals: Record<string, string>[] = []
  const options: Record<string, string>[] = []
  await page.route('**/api/v1/admin-users/options**', (r) => {
    options.push(Object.fromEntries(new URL(r.request().url()).searchParams))
    return ok(r, {
      items: [{ id: first.operator_id, username: 'fang_ning', real_name: '方宁' }],
      total: 1,
      page: 1,
      page_size: 10,
    })
  })
  await page.route('**/api/v1/operation-logs**', (r) => {
    const req = r.request()
    expect(req.method()).toBe('GET')
    expect(req.headers()['x-csrf-token']).toBeUndefined()
    expect(req.headers().authorization).toBeUndefined()
    const u = new URL(req.url())
    const q = Object.fromEntries(u.searchParams)
    if (u.pathname === root + '/definitions') return ok(r, defs)
    if (u.pathname === root + '/summary') {
      totals.push(q)
      return ok(r, summary)
    }
    if (u.pathname === root) {
      lists.push(q)
      const page = Number(q.page),
        page_size = Number(q.page_size)
      const items = Array.from({ length: page_size }, (_, i) => {
        const n = i + (page - 1) * page_size
        if (!n && !q.success) return first
        const d = defs[n % 4]!
        return {
          ...first,
          id: String(500 - n),
          operator_id: q.operator_id ?? summary.recent_operators[n % 5]!.operator_id,
          operator_name: q.operator_id
            ? first.operator_name
            : summary.recent_operators[n % 5]!.operator_name,
          created_at: new Date(Date.parse(first.created_at) - n * 60000).toISOString(),
          action: q.action ?? (n === 4 ? 'new.test' : d.action),
          module: q.module ?? (n === 4 ? 'new' : d.module),
          ip_address: n === 1 ? null : '192.0.2.' + (n + 1),
          success: q.success !== undefined ? q.success === 'true' : n !== 3,
        }
      })
      return ok(r, {
        items,
        total: summary.total,
        page,
        page_size,
        snapshot_id: first.id,
      } satisfies components['schemas']['LogPage'])
    }
    const id = u.pathname.split('/').at(-1)
    if (id === first.id)
      return ok(r, {
        ...first,
        request_id: 'original_1',
        details: {
          id: '137',
          username: 'new_staff',
          real_name: '李林',
          initial_password: 'must-not-appear',
        },
      })
    return ok(r, {
      ...first,
      id,
      module: 'auth',
      action: 'auth.login',
      details: null,
      request_id: 'original_2',
    })
  })
  return { lists, totals, options }
}
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const combo = (page: Page, name: string) => page.getByRole('combobox', { name, exact: true })
async function choose(page: Page, name: string, text: string) {
  await combo(page, name).press('Enter')
  await page.getByRole('option', { name: text, exact: true }).click()
}
const defaults = { page: '1', page_size: '10' }
test('匿名直接访问不请求日志', async ({ page }) => {
  const calls = await mock(page)
  await page.goto('/operation-logs')
  await expect(page).toHaveURL(/\/login$/)
  expect(calls.lists).toHaveLength(0)
  expect(calls.totals).toHaveLength(0)
})
test('首页全局卡片、历史姓名、业务字段白名单与关闭焦点', async ({ page, api }) => {
  api.signedIn = true
  await page.clock.setFixedTime(new Date('2026-12-18T06:51:11Z'))
  api.identity.expires_at = '2026-12-18T12:00:00Z'
  const { lists, totals } = await mock(page)
  await page.goto('/')
  await expect(page).toHaveURL(/\/operation-logs$/)
  const stats = page.getByRole('region', { name: '全局操作统计' })
  await expect(stats.getByRole('article')).toHaveCount(4)
  for (const text of ['12,856', '12,840', '16', '99.88%', '8,620', '4,236', '方晓宁', '14:51:11'])
    await expect(stats).toContainText(text)
  await expect(stats.getByRole('listitem')).toHaveCount(7)
  const recent = stats.getByRole('article').filter({ hasText: '最近活跃操作人' })
  await expect(recent.locator('time')).toHaveText(['14:51:11'])
  await expect(recent.locator('time')).toHaveAttribute('datetime', '2026-12-18T06:51:11.000Z')
  await expect(recent).not.toContainText('14:32:05')
  await expect(page.getByText('14:51:11')).toHaveCount(1)
  await expect(page.getByRole('table').locator('tbody tr')).toHaveCount(10)
  expect(lists).toEqual([defaults])
  expect(totals).toEqual([{ snapshot_id: first.id }])
  const table = page.getByRole('table')
  for (const text of [
    '方晓宁',
    first.ip_address,
    '未知',
    '失败',
    '未知操作（new.test）',
    '未知模块（new）',
  ])
    await expect(table).toContainText(text)
  const trigger = button(page, '详情').first()
  await trigger.press('Enter')
  const dialog = page.getByRole('dialog', { name: '操作详情' })
  for (const label of ['新账号信息', '新账号 ID', '新账号用户名', '新账号姓名'])
    await expect(dialog.getByText(label, { exact: true })).toBeVisible()
  await expect(dialog).not.toContainText(/新管理员|无额外业务详情/)
  for (const text of ['方晓宁', '李林', '137', 'new_staff', 'original_1', first.id])
    await expect(dialog).toContainText(text)
  await expect(dialog).not.toContainText(/must-not-appear|initial_password|test_log/)
  await page.keyboard.press('Escape')
  await expect(trigger).toBeFocused()
  await button(page, '详情').nth(2).click()
  await expect(dialog).toContainText('本次操作无额外业务详情')
  await expect(dialog).not.toContainText('new_staff')
  await checkStorage(page, 'new_staff', first.operator_name, first.id)
})
test('医疗机构筛选和统计来自后端，详情只读操作时的三个快照字段', async ({ page, api }, info) => {
  api.signedIn = true
  await mock(page)
  const module = 'medical_institutions'
  const module_name = '医疗机构'
  const actions = [
    ['create', '新增医疗机构'],
    ['update', '编辑医疗机构'],
    ['disable', '停用医疗机构'],
    ['enable', '启用医疗机构'],
  ] as const
  const definitions = actions.map(([key, name]) => ({
    module,
    module_name,
    action: module + '.' + key,
    name,
  }))
  const snapshot = {
    id: '10000000000000000000',
    institution_code: 'MI000009',
    institution_name: '测试机构原名',
  } satisfies components['schemas']['InstitutionSnapshot']
  const rows = definitions.map(({ action }, i) => ({
    ...first,
    id: String(21 + i),
    module,
    action,
  }))
  const queries: Record<string, string>[] = []
  const requests: string[] = []
  page.on('request', (r) => {
    const path = new URL(r.url()).pathname
    if (path.startsWith('/api/')) requests.push(r.method() + ' ' + path)
  })
  await page.route('**' + root + '/definitions', (r) => ok(r, [...defs, ...definitions]))
  await page.route('**' + root + '/summary**', (r) =>
    ok(r, { ...summary, top_modules: [{ module, module_name, count: 4 }] }),
  )
  await page.route(
    (url) => url.pathname === root,
    (r) => {
      const q = Object.fromEntries(new URL(r.request().url()).searchParams)
      queries.push(q)
      const items = rows.filter((row) => !q.action || q.action === row.action)
      return ok(r, { items, total: items.length, page: 1, page_size: 10, snapshot_id: '24' })
    },
  )
  await page.route(
    (url) => /^\/api\/v1\/operation-logs\/2[1-4]$/.test(url.pathname),
    (r) => {
      const id = new URL(r.request().url()).pathname.split('/').at(-1)
      return ok(r, {
        ...rows.find((row) => row.id === id),
        details: null,
        request_id: 'test_' + id,
        institution: {
          ...snapshot,
          institution_name: id === '21' ? snapshot.institution_name : '测试机构新名',
          contact_name: '不应显示的联系人',
          contact_phone: '13800001234',
          remark: '不应显示的备注',
        },
      })
    },
  )
  await page.goto('/operation-logs')
  await expect(page.getByRole('region', { name: '全局操作统计' })).toContainText('医疗机构 · 4次')
  await choose(page, '操作模块', module_name)
  await button(page, '查询').click()
  await expect.poll(() => queries.at(-1)).toEqual({ ...defaults, module })
  const dialog = page.getByRole('dialog')
  for (const [i, { name }] of definitions.entries()) {
    const row = page.getByRole('row').filter({ hasText: name })
    await expect(row).toContainText(module_name)
    await row.getByRole('button', { name: '详情' }).click()
    const section = dialog.locator('section').filter({ hasText: '医疗机构信息' })
    await expect(section.locator('dt')).toHaveText(['机构 ID', '机构编码', '机构名称'])
    await expect(section.locator('dd')).toHaveText([
      snapshot.id,
      snapshot.institution_code,
      i === 0 ? snapshot.institution_name : '测试机构新名',
    ])
    await expect(dialog).not.toContainText(
      /不应显示|13800001234|新管理员信息|新账号信息|无额外业务详情/,
    )
    if (!i)
      await page.screenshot({
        path: info.outputPath('institution-log.png'),
        animations: 'disabled',
      })
    await page.keyboard.press('Escape')
    await expect(dialog).toBeHidden()
    expect(requests.at(-1)).toBe('GET ' + root + '/' + (21 + i))
  }
  await choose(page, '操作行为', '编辑医疗机构')
  await button(page, '查询').click()
  await expect
    .poll(() => queries.at(-1))
    .toEqual({ ...defaults, module, action: module + '.update' })
  await expect(page.getByRole('row')).toHaveCount(2)
  expect(
    requests.some((path) => path.includes('/medical-institutions') || !path.startsWith('GET ')),
  ).toBe(false)
})

test('机构快照格式错误时拒绝展示，重试可读空快照的原开户详情', async ({ page, api }) => {
  api.signedIn = true
  await mock(page)
  const data = {
    ...first,
    request_id: 'test_1',
    details: { id: '137', username: 'new_staff', real_name: '李林' },
  }
  let invalid = true
  await page.route('**' + root + '/' + first.id, (r) =>
    ok(r, {
      ...data,
      institution: invalid
        ? { id: 1, institution_code: 'MI000001', institution_name: '错误快照' }
        : null,
    }),
  )
  await page.goto('/operation-logs')
  await button(page, '详情').first().click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('服务响应异常')
  await expect(dialog).not.toContainText('错误快照')
  invalid = false
  await button(page, '重试').click()
  await expect(dialog).toContainText('李林')
  await expect(dialog).not.toContainText(/医疗机构信息|无额外业务详情/)
})

test('组合查询和快照，刷新沿用已提交条件，重置和联动', async ({ page, api }) => {
  api.signedIn = true
  const { lists, totals, options } = await mock(page)
  await page.goto('/operation-logs')
  await choose(page, '操作行为', '创建管理员')
  await expect(page.locator('form')).toContainText('管理员管理')
  await choose(page, '操作模块', '身份认证')
  await expect(page.locator('form')).not.toContainText('创建管理员')
  await choose(page, '操作行为', '登录')
  await choose(page, '操作结果', '失败')
  for (const name of ['开始日期', '结束日期']) {
    const input = page.getByLabel(name, { exact: true })
    await input.fill('2026-12-18')
    await input.press('Enter')
  }
  const operator = combo(page, '操作人')
  await operator.click()
  await operator.fill('fang')
  await expect.poll(() => options.at(-1)?.keyword).toBe('fang')
  await page.getByRole('option', { name: /fang_ning/ }).click()
  await button(page, '查询').click()
  const filters = {
    ...defaults,
    operator_id: first.operator_id,
    action: 'auth.login',
    module: 'auth',
    success: 'false',
    created_at_start: '2026-12-17T16:00:00.000Z',
    created_at_end: '2026-12-18T16:00:00.000Z',
  }
  await expect.poll(() => lists.at(-1)).toEqual(filters)
  await choose(page, '操作结果', '成功')
  await button(page, '下一页').click()
  await expect.poll(() => lists.at(-1)).toEqual({ ...filters, page: '2', snapshot_id: first.id })
  await choose(page, '每页条数', '20 条 / 页')
  await expect
    .poll(() => lists.at(-1))
    .toEqual({ ...filters, page_size: '20', snapshot_id: first.id })
  expect(totals).toHaveLength(1)
  await button(page, '刷新').click()
  await expect.poll(() => lists.at(-1)).toEqual({ ...filters, page_size: '20' })
  await expect.poll(() => totals.at(-1)).toEqual({})
  await button(page, '重置').click()
  await expect.poll(() => lists.at(-1)).toEqual(defaults)
  await expect(page.getByRole('table')).toContainText('方晓宁')
})
test('列表、定义和统计独立失败可重试，详情 404 和会话失效', async ({ page, api }) => {
  api.signedIn = true
  await mock(page)
  for (const path of [root + '?**', root + '/definitions', root + '/summary'])
    await page.route('**' + path, (r) => failure(r, 503, 'DATABASE_UNAVAILABLE'), { times: 1 })
  await page.goto('/operation-logs')
  await expect(button(page, '重试')).toHaveCount(3)
  await expect(page.getByText('暂无操作日志')).toHaveCount(0)
  for (let i = 0; i < 3; i++) await button(page, '重试').first().click()
  await expect(page.getByRole('table')).toContainText('创建管理员')
  await expect(page.getByText('操作结果统计')).toBeVisible()
  await page.route(
    '**' + root + '/' + first.id,
    (r) => failure(r, 404, 'OPERATION_LOG_NOT_FOUND'),
    { times: 1 },
  )
  await button(page, '详情').first().click()
  await expect(page.getByRole('dialog')).toContainText('该操作日志不存在或不可查看')
  await page.route('**' + root + '/' + first.id, (r) => failure(r, 401, 'AUTH_UNAUTHORIZED'), {
    times: 1,
  })
  await button(page, '重试').click()
  await expect(page).toHaveURL(/\/login$/)
  await expect(page.locator('body')).not.toContainText(/方晓宁|private-server-detail/)
})
test('零记录、无匹配和清除条件', async ({ page, api }) => {
  api.signedIn = true
  await page.goto('/operation-logs')
  await expect(page.getByText('暂无操作日志')).toBeVisible()
  await expect(page.getByText('暂无操作人')).toBeVisible()
  await expect(page.locator('article time')).toHaveCount(0)
  expect(api.count('GET ' + root + '/summary')).toBe(0)
  await button(page, '刷新统计').click()
  await expect(page.locator('article time')).toHaveCount(1)
  expect(api.count('GET ' + root + '/summary')).toBe(1)
  await page.route('**' + root + '?**', (r) =>
    ok(r, { items: [], page: 1, page_size: 10, total: 0, snapshot_id: null }),
  )
  await choose(page, '操作结果', '失败')
  await button(page, '查询').click()
  await expect(page.getByText('未找到匹配的操作日志')).toBeVisible()
  await button(page, '重置筛选').click()
  await expect(page.getByText('暂无操作日志')).toBeVisible()
})
test('后到的旧列表响应不会覆盖重置后的新记录', async ({ page, api }) => {
  api.signedIn = true
  await mock(page)
  let release!: () => void
  const gate = new Promise<void>((resolve) => {
    release = resolve
  })
  let started = false
  await page.route(
    '**' + root + '?**',
    async (r) => {
      started = true
      await gate
      await ok(r, { items: [], page: 1, page_size: 10, total: 0, snapshot_id: null })
    },
    { times: 1 },
  )
  await page.goto('/operation-logs')
  await expect.poll(() => started).toBe(true)
  await expect(page.getByText('正在加载操作日志…')).toBeVisible()
  await button(page, '重置').click()
  await expect(page.getByRole('table')).toContainText('方晓宁')
  release()
  await expect(page.getByText('操作结果统计')).toBeVisible()
  await expect(page.getByRole('table')).toContainText('方晓宁')
})
test('多尺寸导航、表格内滚动、缩放和小屏详情', async ({ page, api }, info) => {
  api.signedIn = true
  await mock(page)
  await page.goto('/health')
  await page.getByRole('button', { name: '系统管理' }).click()
  await page.getByRole('link', { name: '操作日志' }).click()
  await expect(page.getByText('操作结果统计')).toBeVisible()
  await expect(page.getByRole('table')).toContainText('创建管理员')
  for (const width of [1440, 1280, 1024, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 900 })
    const nav = page.getByRole('navigation', { name: width < 768 ? '移动导航' : '主导航' })
    if (width === 768) await nav.getByRole('button', { name: '系统管理' }).click()
    await expect(nav.getByRole('link', { name: '操作日志' })).toHaveAttribute(
      'aria-current',
      'page',
    )
    await expect(button(page, '刷新')).toBeInViewport()
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width,
    )
    const scroll = page.getByLabel('操作日志列表，可横向滚动')
    if (width < 768)
      expect(await scroll.evaluate((node) => node.scrollWidth > node.clientWidth)).toBe(true)
    if ([1440, 1280, 390, 320].includes(width))
      await page.screenshot({
        path: info.outputPath('logs-' + width + '.png'),
        fullPage: width === 390,
      })
  }
  await button(page, '详情').first().click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('李林')
  await expect(dialog.getByRole('button', { name: '关闭', exact: true }).last()).toBeInViewport({
    ratio: 1,
  })
  expect(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
  await page.setViewportSize({ width: 1280, height: 800 })
  await page.getByRole('button', { name: '切换到暗色主题' }).click()
  await page.getByRole('heading', { name: '操作日志', exact: true }).hover()
  await expect(page.locator('[role="tooltip"]').filter({ hasText: '切换到亮色主题' })).toBeHidden()
  await page.screenshot({ path: info.outputPath('logs-dark.png'), animations: 'disabled' })
  await button(page, '详情').first().click()
  await expect(dialog).toContainText('李林')
  await page.screenshot({ path: info.outputPath('detail.png'), animations: 'disabled' })
  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
  await page.evaluate(() => {
    document.body.style.zoom = '1.5'
  })
  await expect(button(page, '刷新')).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(1280)
  await expect(button(page, '刷新统计')).toBeInViewport({ ratio: 1 })
})
test('新增操作随定义生效，超长姓名与异常详情不会破坏页面', async ({ page, api }) => {
  api.signedIn = true
  await mock(page)
  const long = '长姓名测试'.repeat(10)
  await page.route('**' + root + '/definitions', (r) =>
    ok(r, [...defs, { module: 'new', module_name: '新模块', action: 'new.test', name: '新操作' }]),
  )
  await page.route('**' + root + '/summary**', (r) =>
    ok(r, {
      ...summary,
      recent_operators: [{ ...summary.recent_operators[0], operator_name: long }],
    }),
  )
  await page.route('**' + root + '/' + first.id, (r) =>
    ok(r, { ...first, id: '333', request_id: 'invalid', details: null }),
  )
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/operation-logs')
  await expect(page.getByText(long)).toBeVisible()
  await expect(page.getByRole('table')).toContainText('新操作')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await button(page, '详情').first().click()
  await expect(page.getByRole('dialog')).toContainText('服务响应异常')
  await expect(page.getByRole('dialog')).not.toContainText('invalid')
})

test('总览刷新只请求最新汇总，保留分页快照、筛选草稿和错误前的统计', async ({ page, api }) => {
  api.signedIn = true
  await page.clock.setFixedTime(new Date('2026-12-18T06:55:10Z'))
  api.identity.expires_at = '2026-12-18T12:00:00Z'
  const { lists, totals } = await mock(page)
  const requests: string[] = []
  page.on('request', (r) => {
    const url = new URL(r.url())
    if (url.pathname.startsWith('/api/'))
      requests.push(r.method() + ' ' + url.pathname + url.search)
  })
  await page.goto('/operation-logs')
  const refresh = button(page, '刷新统计')
  await expect(refresh).toBeVisible()
  await choose(page, '操作结果', '失败')
  await button(page, '查询').click()
  await button(page, '下一页').click()
  await expect(page.getByText('第 2 页', { exact: false })).toBeVisible()
  await choose(page, '操作结果', '成功')
  const listCount = lists.length
  const stats = page.getByRole('region', { name: '全局操作统计' })
  await page.route('**' + root + '/summary', (r) => failure(r, 503, 'DATABASE_UNAVAILABLE'), {
    times: 1,
  })
  await page.clock.setFixedTime(new Date('2026-12-18T07:00:20Z'))
  requests.length = 0
  await refresh.click()
  await expect(page.getByRole('alert')).toContainText('统计刷新失败')
  await expect(stats).toContainText('12,856')
  await expect(stats).toContainText('14:55:10')
  let release!: () => void
  const wait = new Promise<void>((resolve) => {
    release = resolve
  })
  await page.route(
    '**' + root + '/summary',
    async (r) => {
      await wait
      await ok(r, {
        ...summary,
        total: 12857,
        success_count: 12841,
        snapshot_id: '9007199254741000',
        updated_at: '2026-12-18T07:08:09Z',
      })
    },
    { times: 1 },
  )
  await page.clock.setFixedTime(new Date('2026-12-18T07:10:15Z'))
  const sent = page.waitForRequest((r) => r.url().endsWith(root + '/summary'))
  await button(page, '重试').click()
  await sent
  await page.clock.setFixedTime(new Date('2026-12-18T07:13:55Z'))
  await expect(refresh).toBeDisabled()
  release()
  await expect(stats).toContainText('12,857')
  await expect(stats).toContainText('当前快照 #9007199254741000')
  await expect(stats.locator('time')).toHaveText(['15:10:15'])
  await expect(page.getByRole('alert')).toHaveCount(0)
  await expect(page.locator('form')).toContainText('成功')
  expect(requests).toEqual(['GET ' + root + '/summary', 'GET ' + root + '/summary'])
  expect(lists).toHaveLength(listCount)
  expect(totals).toHaveLength(1)
  await button(page, '下一页').click()
  await expect
    .poll(() => lists.at(-1))
    .toEqual({ ...defaults, page: '3', success: 'false', snapshot_id: first.id })
})

test('表格按模块编码和操作人 ID 跟随卡片颜色，统计重排后同步', async ({ page, api }) => {
  api.signedIn = true
  await mock(page)
  const people = summary.recent_operators
    .slice(0, 2)
    .map((person) => ({ ...person, operator_name: '同名' }))
  const modules = [...summary.top_modules]
  const secondId = people[1]!.operator_id
  await page.route('**' + root + '/summary**', (r) =>
    ok(r, { ...summary, recent_operators: people, top_modules: modules }),
  )
  await page.route('**' + root + '?**', (r) =>
    ok(r, {
      items: [
        first,
        {
          ...first,
          id: '22',
          operator_id: secondId,
          module: 'auth',
          action: 'auth.login',
        },
        { ...first, id: '21', operator_id: '12345', module: 'other' },
      ],
      page: 1,
      page_size: 10,
      total: 3,
      snapshot_id: first.id,
    }),
  )
  await page.goto('/operation-logs')
  const rows = page.getByRole('table').locator('tbody tr')
  const color = (el: Locator) => el.evaluate((node) => getComputedStyle(node).backgroundColor)
  async function check() {
    for (const [name, column, keys, order] of [
      ['高频操作模块', 3, modules.map((x) => x.module), ['admin_users', 'auth']],
      ['最近活跃操作人', 1, people.map((x) => x.operator_id), [first.operator_id, secondId]],
    ] as const) {
      const items = page.getByRole('list', { name }).getByRole('listitem')
      const labels = rows.locator('td:nth-child(' + (column + 1) + ') > *')
      const colors = await Promise.all([color(items.nth(0)), color(items.nth(1))])
      expect(colors[0]).not.toBe(colors[1])
      for (const [i, key] of order.entries())
        expect(await color(labels.nth(i))).toBe(colors[keys.indexOf(key)])
      expect(colors).not.toContain(await color(labels.nth(2)))
    }
  }
  await check()
  people.reverse()
  modules.reverse()
  await button(page, '刷新统计').click()
  await expect(
    page.getByRole('list', { name: '高频操作模块' }).getByRole('listitem').first(),
  ).toContainText('管理员管理')
  await check()
  await button(page, '切换到暗色主题').click()
  await check()
})
test('模块和操作人列表各自滚动，条目底色不同', async ({ page, api }) => {
  api.signedIn = true
  await mock(page)
  await page.route('**' + root + '/summary**', (r) =>
    ok(r, {
      ...summary,
      top_modules: Array.from({ length: 5 }, (_, i) => ({
        module: 'module' + i,
        module_name: '模块' + i,
        count: 5 - i,
      })),
    }),
  )
  await page.goto('/operation-logs')
  for (const name of ['高频操作模块', '最近活跃操作人']) {
    const list = page.getByRole('list', { name })
    await expect(list.getByRole('listitem')).toHaveCount(5)
    const colors = await list
      .getByRole('listitem')
      .evaluateAll((nodes) => nodes.map((el) => getComputedStyle(el).backgroundColor))
    expect(new Set(colors).size).toBe(5)
    await list.press('End')
    await expect.poll(() => list.evaluate((el) => el.scrollTop)).toBeGreaterThan(0)
    await list.press('Home')
    await expect.poll(() => list.evaluate((el) => el.scrollTop)).toBe(0)
  }
})
test('四张等宽统计卡展示全成功快照、模块次数和单个请求时间', async ({ page, api }, info) => {
  api.signedIn = true
  api.identity.expires_at = '2026-12-18T12:00:00Z'
  await page.clock.setFixedTime(new Date('2026-12-18T06:35:26Z'))
  await page.setViewportSize({ width: 1314, height: 800 })
  const sample = {
    ...summary,
    snapshot_id: '10086',
    total: 286,
    success_count: 286,
    failure_count: 0,
    top_modules: [
      { ...summary.top_modules[0]!, count: 164 },
      { ...summary.top_modules[1]!, count: 122 },
    ],
    recent_operators: ['张三', '李四', '王五'].map((operator_name, i) => ({
      ...summary.recent_operators[i]!,
      operator_id: String(i + 1),
      operator_name,
      count: [115, 98, 73][i]!,
    })),
  } satisfies components['schemas']['LogSummary']
  await page.route('**' + root + '/summary**', (r) => ok(r, sample))
  await page.route('**' + root + '?**', (r) =>
    ok(r, {
      items: Array.from({ length: 10 }, (_, i) => {
        const person = sample.recent_operators[i % 3]!
        return {
          ...first,
          id: String(10086 - i),
          operator_id: person.operator_id,
          operator_name: person.operator_name,
          created_at: new Date(Date.parse(first.created_at) - i * 3600000).toISOString(),
        }
      }),
      total: 286,
      page: 1,
      page_size: 10,
      snapshot_id: sample.snapshot_id,
    } satisfies components['schemas']['LogPage']),
  )
  await page.route('**' + root + '/definitions', (r) => ok(r, defs))
  await page.goto('/operation-logs')
  const stats = page.getByRole('region', { name: '全局操作统计' })
  await expect(stats.locator('time')).toHaveText(['14:35:26'])
  for (const text of [
    '286',
    '成功率 100.0%',
    '当前快照 #10086',
    '身份认证 · 164次',
    '管理员管理 · 122次',
    '张三',
    '李四',
    '王五',
  ])
    await expect(stats).toContainText(text)
  const boxes = await stats
    .getByRole('article')
    .evaluateAll((nodes) => nodes.map((el) => el.getBoundingClientRect().toJSON()))
  expect(boxes).toHaveLength(4)
  const form = await page.locator('form').boundingBox()
  const table = await page.getByRole('table').boundingBox()
  expect(form!.x + form!.width).toBeLessThan(boxes[0].left)
  expect(boxes[2].top).toBeGreaterThan(boxes[0].bottom)
  expect(table!.y).toBeGreaterThan(Math.max(form!.y + form!.height, boxes[3].bottom))
  for (const [i, box] of boxes.entries()) {
    expect(box.top).toEqual(boxes[i < 2 ? 0 : 2].top)
    await expect(stats.getByRole('article').nth(i)).toHaveCSS('background-image', /linear-gradient/)
    expect(Math.abs(box.width - boxes[0].width)).toBeLessThan(1)
  }
  await stats.screenshot({ path: info.outputPath('cards.png'), animations: 'disabled' })
})
for (const [action, change, values] of [
  [
    'departments.update',
    { directory: { id: '786', changed_fields: ['name', 'description'] } },
    ['部门变更', '786', '名称、说明'],
  ],
  [
    'roles.update_permissions',
    { directory: { id: '785', added: ['ods.view'], removed: ['ods.old'] } },
    ['785', 'ods.view', 'ods.old'],
  ],
  [
    'admin_users.update_memberships',
    {
      membership: {
        id: '761',
        added_departments: ['762'],
        removed_departments: ['763'],
        added_roles: ['764'],
        removed_roles: ['765'],
      },
    },
    ['761', '762', '763', '764', '765'],
  ],
] as const) {
  test(action + ' 展示归属或授权变化，忽略额外字段', async ({ page, api }) => {
    api.signedIn = true
    await mock(page)
    const row = { ...first, action, module: action.split('.')[0]! }
    await page.route('**/api/v1/operation-logs?*', (r) =>
      ok(r, { items: [row], total: 1, page: 1, page_size: 10, snapshot_id: first.id }),
    )
    await page.route('**/api/v1/operation-logs/' + first.id, (r) =>
      ok(r, {
        ...row,
        details: null,
        request_id: 'audit_12',
        ...change,
        private_note: 'sensitive-test',
      }),
    )
    await page.goto('/operation-logs')
    await button(page, '详情').first().click()
    const d = page.getByRole('dialog')
    for (const value of values) await expect(d).toContainText(value)
    await expect(d).not.toContainText(/sensitive-test|无额外业务详情/)
  })
}
