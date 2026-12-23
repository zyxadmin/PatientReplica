import type { Page, Route } from '@playwright/test'
import type { components } from '../../src/types/generated/openapi'
import {
  adminLeaves as all,
  current,
  test,
  expect,
  change,
  checkStorage,
  failure,
  logout,
  type AuthApi,
} from './auth-api'

type Schema = components['schemas']
const origin = 'http://127.0.0.1:5178'
const sessionCookie = {
  url: 'https://127.0.0.1:5178/',
  name: '__Host-pr_session',
  value: 'fixture-only',
  secure: true,
  httpOnly: true,
}
function gate() {
  let release!: () => void
  const wait = new Promise<void>((resolve) => {
    release = resolve
  })
  return { wait, release }
}
const me = '/api/v1/admin-users/me'
const permissions = me + '/permissions'
const root = '/api/v1/medical-institutions'
const view = 'medical_institutions.view'
const row: Schema['InstitutionRow'] = {
  id: '81',
  institution_code: 'MI000081',
  institution_name: '测试机构甲',
  institution_type: 1,
  hospital_grade: 1,
  province: '浙江省',
  city: '杭州市',
  contact_name: '陈宁',
  contact_phone: '0571-****5678',
  status: 1,
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-02T00:00:00Z',
}
const detail: Schema['InstitutionDetail'] = {
  ...row,
  contact_phone: '0571-12345678',
  remark: '仅供详情查看',
}
const account = (page: Page) => page.getByRole('button', { name: '方宁，用户菜单' })
const empty = (page: Page) => page.getByText(/暂无.*权限|暂无可访问/).first()
const deniedMenus = /操作日志|管理员管理|用户管理|原始数据管理|模型中心|知识库管理/
function ok(route: Route, data: unknown) {
  return route.fulfill({ json: { code: 'SUCCESS', message: 'ok', data, request_id: 'mock_01' } })
}

async function setup(page: Page, api: AuthApi, leaves: string[] = []) {
  await page.context().addCookies([sessionCookie])
  api.signedIn = true
  const state = {
    grants: { is_admin: false, permissions: leaves } as Schema['MyPermissions'],
    reads: 0,
    calls: [] as string[],
    rejectList: false,
  }
  await page.route('**/api/v1/**', async (route) => {
    const req = route.request()
    expect(new URL(req.url()).origin).toBe(origin)
    const path = new URL(req.url()).pathname
    if (path === permissions) {
      expect(api.signedIn).toBe(true)
      expect(req.method()).toBe('GET')
      expect(req.headers().authorization).toBeUndefined()
      expect(await req.headerValue('cookie')).toContain('__Host-pr_session=fixture-only')
      state.reads++
      return ok(route, state.grants)
    }
    if (
      path.startsWith(root) ||
      path.startsWith('/api/v1/ods') ||
      path.startsWith('/api/v1/operation-logs') ||
      path.startsWith('/api/v1/admin-users')
    ) {
      state.calls.push(req.method() + ' ' + path)
    }
    if (path === '/api/v1/admin-users' || path.startsWith('/api/v1/ods'))
      return failure(route, 403, 'AUTH_FORBIDDEN')
    if (path === me && req.method() === 'GET') {
      const { id, username, real_name } = api.identity
      return ok(route, {
        id,
        username,
        real_name,
        phone: '13900000000',
        email: null,
        status: 1,
        created_at: row.created_at,
        password_updated_at: row.updated_at,
      } satisfies Schema['AdminProfile'])
    }
    if (path.startsWith(root)) {
      expect(req.method()).toBe('GET')
      if (path === root + '/next-code') return ok(route, { institution_code: 'MI000082' })
      if (path === root + '/summary')
        return ok(route, {
          total: 1,
          enabled_count: 1,
          disabled_count: 0,
        } satisfies Schema['InstitutionSummary'])
      if (path === root + '/' + row.id) return ok(route, detail)
      expect(path).toBe(root)
      if (state.rejectList) return failure(route, 403, 'AUTH_FORBIDDEN')
      return ok(route, {
        items: [row],
        total: 1,
        page: 1,
        page_size: Number(new URL(req.url()).searchParams.get('page_size')),
      } satisfies Schema['InstitutionPage'])
    }
    return route.fallback()
  })
  return state
}
async function login(page: Page, username = 'fang_ning') {
  await page.getByLabel('用户名', { exact: true }).fill(username)
  await page.getByLabel('密码', { exact: true }).fill('sample-only')
  await expect(page.locator('form img')).toHaveAttribute('src', /^data:image/)
  await page.getByLabel('图形验证码', { exact: true }).fill('K7M3P')
  await page.getByRole('button', { name: '立即登录' }).click()
}
test('普通用户登录，权限返回前不发业务请求，仅查看机构不可写入', async ({ page, api }) => {
  const s = await setup(page, api, [view])
  api.signedIn = false
  await page.goto('/')
  await expect(page).toHaveURL('/login')
  expect(s.reads).toBe(0)
  const { wait, release } = gate()
  await page.route(
    '**' + permissions,
    async (r) => {
      await wait
      await r.fallback()
    },
    { times: 1 },
  )
  const first = page.waitForRequest(
    (r) =>
      r.url().endsWith(permissions) ||
      new URL(r.url()).pathname.startsWith('/api/v1/operation-logs'),
    { timeout: 8000 },
  )
  await login(page)
  try {
    expect(new URL((await first).url()).pathname).toBe(permissions)
    expect(s.calls).toEqual([])
    await expect(page.locator('nav').getByText(deniedMenus)).toHaveCount(0)
  } finally {
    release()
  }
  await expect(page).toHaveURL('/medical-institutions')
  const nav = page.getByRole('navigation', { name: '主导航' })
  await expect(nav.getByRole('link', { name: '医疗机构' })).toBeVisible()
  await expect(nav).not.toContainText(deniedMenus)
  const menuSearch = nav.getByRole('searchbox', { name: '搜索菜单' })
  await menuSearch.fill('管理')
  await expect(nav.getByText('未找到匹配的菜单')).toBeVisible()
  await menuSearch.fill('数据中心')
  await expect(nav.getByRole('link')).toHaveText(['医疗机构'])
  await menuSearch.press('Escape')
  const result = page.getByRole('row').filter({ hasText: row.institution_code })
  await expect(result).toContainText('0571-****5678')
  await expect(page.locator('body')).not.toContainText(/0571-12345678|仅供详情查看/)
  await expect(page.getByRole('button', { name: /新增医疗机构|^编辑$|^启用$|^停用$/ })).toHaveCount(
    0,
  )
  await result.getByRole('button', { name: '详情' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText(detail.contact_phone!)
  await expect(dialog).toContainText(detail.remark!)
  await expect(dialog.getByRole('button', { name: /编辑|停用/ })).toHaveCount(0)
  expect(s.calls.sort()).toEqual(
    [root, root + '/summary', root + '/' + row.id].map((p) => 'GET ' + p).sort(),
  )
  await checkStorage(page, ...all, 'is_admin', detail.contact_phone!)
})
test('管理员恢复会话先读取权限，首页可用日志', async ({ page, api }) => {
  const s = await setup(page, api, all)
  s.grants.is_admin = true
  const identity = gate()
  const grants = gate()
  let requested = false
  api.reply.set(current, async (route) => {
    await identity.wait
    await ok(route, api.identity)
  })
  await page.route(origin + permissions, async (route) => {
    requested = true
    await grants.wait
    await route.fallback()
  })
  try {
    await page.goto('/')
    await expect.poll(() => api.count(current)).toBe(1)
    await page.evaluate(
      () =>
        new Promise<void>((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
        ),
    )
    expect(requested).toBe(false)
    expect(s.calls).toEqual([])
    identity.release()
    await expect.poll(() => requested || s.calls.length > 0).toBe(true)
    expect(s.calls).toEqual([])
    expect(requested).toBe(true)
    await page.evaluate(
      () =>
        new Promise<void>((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
        ),
    )
    expect(s.calls).toEqual([])
    await expect(page.locator('nav').getByText(deniedMenus)).toHaveCount(0)
  } finally {
    identity.release()
    grants.release()
  }
  await expect(page).toHaveURL('/operation-logs')
  await expect.poll(() => s.calls).toContain('GET /api/v1/operation-logs')
  expect(s.reads).toBeGreaterThan(0)
  await expect(page.getByRole('link', { name: '管理员管理' })).toBeVisible()
})
for (const path of [
  '/operation-logs',
  '/admin-users',
  '/ods',
  '/medical-institutions',
  '/models/training',
  '/knowledge/bases',
]) {
  test('缺少前置的孤立叶子不能直达 ' + path, async ({ page, api }) => {
    const s = await setup(
      page,
      api,
      all.filter((p) => !p.endsWith('.create') && !p.endsWith('.view')),
    )
    await page.goto(path)
    await expect(empty(page)).toBeVisible()
    await expect(account(page)).toBeVisible()
    for (const nav of await page.locator('nav').all()) {
      await expect(nav).not.toContainText(deniedMenus)
      await expect(nav).not.toContainText('数据中心')
    }
    expect(s.calls).toEqual([])
  })
}
test('空权限允许本人资料、退出及同页切换账号', async ({ page, api }) => {
  const s = await setup(page, api)
  await page.goto('/')
  await expect(empty(page)).toBeVisible()
  await account(page).click()
  await page.getByRole('menuitem', { name: /资料|个人信息/ }).click()
  await expect(page.getByText('13900000000')).toBeVisible()
  expect(s.calls).toEqual(['GET ' + me])
  await page.keyboard.press('Escape')
  await account(page).click()
  await page.getByRole('menuitem', { name: '退出登录' }).click()
  await page.getByRole('dialog').getByRole('button', { name: '退出登录' }).click()
  await expect(page).toHaveURL('/login')
  expect(api.count(logout)).toBe(1)
  api.identity = {
    ...api.identity,
    id: '42',
    real_name: '李明',
    username: 'li_ming',
    csrf_token: 'other-test-token',
  }
  s.grants.permissions = [view]
  await login(page, api.identity.username)
  await expect(page.getByText(row.institution_name)).toBeVisible()
  await expect(page.locator('body')).not.toContainText(/13900000000|方宁/)
})
for (const [code, message] of [
  ['CURRENT_PASSWORD_INVALID', /当前密码错误|当前密码不正确/],
  ['AUTH_CSRF_INVALID', /安全校验|请求校验|刷新页面/],
  ['AUTH_ORIGIN_FORBIDDEN', /来源|来路/],
] as const) {
  test('零权限改密区分 ' + code, async ({ page, api }) => {
    const s = await setup(page, api)
    await page.goto('/')
    await expect(empty(page)).toBeVisible()
    const before = s.reads
    await account(page).click()
    await page.getByRole('menuitem', { name: '修改密码' }).click()
    await page.getByPlaceholder('请输入当前密码').fill('oldPass1')
    await page.getByPlaceholder('请输入新密码').fill('DemoPass9')
    await page.getByPlaceholder('请再次输入新密码').fill('DemoPass9')
    api.failOnce(change, 403, code)
    const save = page.getByRole('button', { name: '确认修改' })
    await save.click()
    await expect(page.getByText(message)).toBeVisible()
    await expect(account(page)).toBeVisible()
    expect(s.reads).toBe(before)
    expect(api.count(change)).toBe(1)
    await save.click()
    await expect(page).toHaveURL('/login')
    expect(api.count(change)).toBe(2)
  })
}
test('权限服务失败不当空权限，手动重试恢复', async ({ page, api }) => {
  const s = await setup(page, api, [view])
  await page.route(origin + permissions, (r) => failure(r, 503, 'AUTH_DEPENDENCY_UNAVAILABLE'), {
    times: 1,
  })
  await page.goto('/medical-institutions')
  const retry = page.getByRole('button', { name: /重试/ })
  await expect(retry).toBeVisible()
  await expect(empty(page)).toHaveCount(0)
  expect(s.calls).toEqual([])
  await retry.click()
  await expect(page.getByText(row.institution_name)).toBeVisible()
})
test('本人权限 401 结束会话', async ({ page, api }) => {
  const s = await setup(page, api, [view])
  await page.route(origin + permissions, (r) => failure(r, 401, 'AUTH_UNAUTHORIZED'), { times: 1 })
  await page.goto('/')
  await expect(page).toHaveURL('/login')
  await expect(page.getByText(/登录已失效/)).toBeVisible()
  expect(s.calls).toEqual([])
})
test('同一页面重进业务刷新授权，撤权不再请求列表', async ({ page, api }) => {
  const s = await setup(page, api, [view])
  await page.goto('/medical-institutions')
  await expect(page.getByText(row.institution_name)).toBeVisible()
  const nav = page.getByRole('navigation', { name: '主导航' })
  await nav.getByRole('link', { name: '系统状态' }).click()
  await expect(page).toHaveURL('/health')
  const before = s.reads
  const calls = s.calls.slice()
  s.grants.permissions = []
  await nav.getByRole('button', { name: '数据中心' }).click()
  await nav.getByRole('link', { name: '医疗机构' }).click()
  await expect(empty(page)).toBeVisible()
  expect(s.reads).toBeGreaterThan(before)
  expect(s.calls).toEqual(calls)
})
for (const revoke of [true, false]) {
  test('机构查询持续 403 只刷新一次，不重放，撤权=' + revoke, async ({ page, api }) => {
    const s = await setup(page, api, [view])
    await page.goto('/medical-institutions')
    await expect(page.getByText(row.institution_name)).toBeVisible()
    const before = s.reads
    if (revoke) s.grants.permissions = []
    s.rejectList = true
    await page.getByRole('button', { name: '查询', exact: true }).click()
    await expect.poll(() => s.reads).toBe(before + 1)
    if (revoke) {
      await expect(empty(page)).toBeVisible()
      await expect(page.locator('body')).not.toContainText(row.institution_name)
      await expect(page.getByRole('navigation', { name: '主导航' })).not.toContainText('数据中心')
    } else {
      await expect(page.getByRole('alert')).toContainText(/权限/)
    }
    await expect(account(page)).toBeVisible()
    await page.waitForLoadState('networkidle')
    expect(s.calls).not.toContain('GET ' + root + '/next-code')
    expect(s.reads).toBe(before + 1)
    expect(s.calls.filter((c) => c === 'GET ' + root)).toHaveLength(2)
    expect(api.count(logout)).toBe(0)
  })
}

test('撤权后迟到的机构详情不能恢复电话和备注', async ({ page, api }) => {
  const s = await setup(page, api, [view])
  const { wait, release } = gate()
  let started = false
  await page.route('**' + root + '/' + row.id, async (r) => {
    started = true
    await wait
    await ok(r, detail)
  })
  await page.goto('/medical-institutions')
  await page.getByRole('button', { name: '详情', exact: true }).click()
  await expect.poll(() => started).toBe(true)
  try {
    await page.keyboard.press('Escape')
    await expect(page.getByRole('dialog')).toBeHidden()
    s.grants.permissions = []
    s.rejectList = true
    await page.getByRole('button', { name: '查询', exact: true }).click()
    await expect(empty(page)).toBeVisible()
  } finally {
    release()
  }
  await page.waitForLoadState('networkidle')
  await expect(page.locator('body')).not.toContainText(/测试机构甲|0571-12345678|仅供详情查看/)
  await expect(account(page)).toBeVisible()
})

test('详情展示期间汇总拒绝，立即移除敏感内容', async ({ page, api }) => {
  const s = await setup(page, api, [view])
  const { wait, release } = gate()
  await page.route('**' + root + '/summary', async (r) => {
    await wait
    await failure(r, 403, 'AUTH_FORBIDDEN')
  })
  await page.goto('/medical-institutions')
  try {
    await page.getByRole('button', { name: '详情', exact: true }).click()
    await expect(page.getByRole('dialog')).toContainText(detail.contact_phone!)
    s.grants.permissions = []
  } finally {
    release()
  }
  await expect(empty(page)).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.locator('body')).not.toContainText(/测试机构甲|0571-12345678|仅供详情查看/)
  await expect(account(page)).toBeVisible()
})
test('九叶普通用户直接访问日志仍不可读取，移动导航只显示授权模块', async ({ page, api }) => {
  const s = await setup(page, api, all)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/operation-logs')
  await expect(account(page)).toBeVisible()
  const mobile = page.getByRole('navigation', { name: '移动导航' })
  await expect(mobile).toBeVisible()
  await expect(mobile).not.toContainText(
    /操作日志|管理员管理|部门管理|角色管理|模型中心|知识库管理/,
  )
  await mobile.getByRole('button', { name: '数据中心' }).click()
  await expect(mobile.getByRole('link', { name: '原始数据管理' })).toBeVisible()
  await expect(mobile.getByRole('link', { name: '医疗机构' })).toBeVisible()
  await expect(mobile).not.toContainText(
    /操作日志|管理员管理|部门管理|角色管理|模型中心|知识库管理/,
  )
  expect(s.calls.every((c) => c === 'GET ' + root || c === 'GET ' + root + '/summary')).toBe(true)
})
test('管理员退出后同标签零权限登录不能沿用原授权', async ({ page, api }) => {
  const s = await setup(page, api, all)
  s.grants.is_admin = true
  await page.goto('/')
  await expect.poll(() => s.calls).toContain('GET /api/v1/operation-logs')
  await account(page).click()
  await page.getByRole('menuitem', { name: '退出登录' }).click()
  await page.getByRole('dialog').getByRole('button', { name: '退出登录' }).click()
  await expect(page).toHaveURL('/login')
  s.calls.length = 0
  api.identity = {
    ...api.identity,
    id: '42',
    real_name: '李明',
    username: 'li_ming',
    csrf_token: 'other-test-token',
  }
  s.grants = { is_admin: false, permissions: [] }
  await login(page, api.identity.username)
  await expect(empty(page)).toBeVisible()
  await expect(page.getByRole('button', { name: '李明，用户菜单' })).toBeVisible()
  await expect(page.getByRole('navigation', { name: '主导航' })).not.toContainText(deniedMenus)
  expect(s.calls).toEqual([])
})

test('旧管理员夹具同源携带会话 Cookie 并提供完整权限', async ({ page, api }) => {
  api.signedIn = true
  await page.context().addCookies([sessionCookie])
  await page.route(origin + '/fixture', (r) =>
    r.fulfill({ contentType: 'text/html', body: '<main></main>' }),
  )
  await page.goto('/fixture')
  const data = await page.evaluate(
    async (path) => (await (await fetch(path)).json()).data,
    permissions,
  )
  expect(data).toEqual({ is_admin: true, permissions: all })
  expect(await api.calls.get('GET ' + permissions)?.[0]?.headerValue('cookie')).toContain(
    '__Host-pr_session=fixture-only',
  )
})
