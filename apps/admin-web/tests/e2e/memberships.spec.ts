import type { Page } from '@playwright/test'
import { test, expect, initial, create, type AuthApi, failure } from './auth-api'
import { btn, box, directory, dept, role, job, unit, ok, type S } from './directory-api'
async function users(page: Page, api: AuthApi) {
  const s = await directory(page, api)
  s.departments.push(
    { ...unit, id: '2', name: '研发部' },
    { ...unit, id: '3', name: '旧部门', status: 0 },
  )
  s.roles.push(
    { ...job, id: '10', name: '编辑员' },
    { ...job, id: '11', name: '旧角色', status: 0 },
    { ...job, id: '12', name: '研发员', department_id: '2' },
    { ...job, id: '13', name: '历史员', department_id: '3' },
  )
  const u: S['AdminDetail'] = {
    id: '55',
    username: 'staff_one',
    real_name: '林秋',
    phone: '13900000001',
    email: null,
    status: 1,
    is_admin: true,
    version: 8,
    created_by: null,
    created_by_name: null,
    created_at: unit.created_at,
    updated_at: unit.created_at,
    password_updated_at: unit.created_at,
    departments: [],
    memberships: [],
  }
  function apply(items: S['Membership'][]) {
    u.memberships = items.map(({ department_id, role_ids }) => {
      const d = s.departments.find((x) => x.id === department_id)!
      return {
        department_id,
        department_name: d.name,
        status: d.status,
        roles: role_ids.map((id) => {
          const r = s.roles.find((x) => x.id === id && x.department_id === department_id)!
          return { id, name: r.name, status: r.status }
        }),
      }
    })
    u.departments = u.memberships.map((m) => ({
      id: m.department_id,
      name: m.department_name,
      status: m.status,
    }))
  }
  apply([
    { department_id: dept, role_ids: [role, '11'] },
    { department_id: '3', role_ids: ['13'] },
  ])
  const queries: URLSearchParams[] = [],
    writes: S['AdminEdit'][] = []
  await page.route(
    (url) => /^\/api\/v1\/admin-users(\/55)?$/.test(url.pathname),
    (r) => {
      const req = r.request(),
        url = new URL(req.url())
      if (req.method() === 'POST') return r.fallback()
      if (url.pathname.endsWith('/55')) {
        if (req.method() === 'PATCH') {
          expect(req.headers()['x-csrf-token']).toBe(api.identity.csrf_token)
          const body: S['AdminEdit'] = req.postDataJSON()
          writes.push(body)
          if (s.reject) return failure(r, ...s.reject)
          expect(body.version).toBe(u.version)
          if (body.memberships) apply(body.memberships)
          u.real_name = body.real_name ?? u.real_name
          u.is_admin = body.is_admin ?? u.is_admin
          u.version++
        } else expect(req.method()).toBe('GET')
        return ok(r, u)
      }
      expect(req.method()).toBe('GET')
      const q = url.searchParams
      queries.push(q)
      const {
        id,
        username,
        real_name,
        phone,
        email,
        status,
        is_admin,
        version,
        created_at,
        created_by,
        created_by_name,
        memberships,
      } = u
      const row = {
        id,
        username,
        real_name,
        phone,
        email,
        status,
        is_admin,
        version,
        created_at,
        created_by,
        created_by_name,
        departments: memberships.map((m) => ({
          id: m.department_id,
          name: m.department_name,
          status: m.status,
          roles: m.roles,
        })),
      } satisfies S['AdminRow']
      const hit =
        (!q.has('department_id') && !q.has('role_id')) ||
        u.memberships.some(
          (m) =>
            (!q.has('department_id') || m.department_id === q.get('department_id')) &&
            (!q.has('role_id') || m.roles.some((r) => r.id === q.get('role_id'))),
        )
      return ok(r, { items: hit ? [row] : [], total: hit ? 1 : 0, page: 1, page_size: 10 })
    },
  )
  return { s, u, queries, writes }
}
async function reopen(page: Page) {
  const d = page.getByRole('dialog')
  await btn(d, '关闭').click()
  await expect(d).toHaveCount(0)
  await btn(page, '编辑').click()
  await expect(btn(d, '保存')).toBeVisible()
}
async function edit(page: Page) {
  await page.goto('/admin-users')
  await expect(page.getByRole('cell', { name: '管理员 管理', exact: true })).toBeVisible()
  await btn(page, '详情').click()
  const d = page.getByRole('dialog')
  await expect(d).toContainText('历史员')
  await expect(d.getByRole('button', { name: /编辑|停用/ })).toHaveCount(0)
  await reopen(page)
  return d
}
test('普通账号按部门展示角色，状态独立，列表不补查详情', async ({ page, api }, info) => {
  const { u } = await users(page, api)
  u.is_admin = false
  u.memberships.push({ department_id: '2', department_name: '研发部', status: 1, roles: [] })
  const reads: string[] = []
  page.on('request', (r) => {
    if (r.url().endsWith('/admin-users/55')) reads.push(r.url())
  })
  await page.goto('/admin-users')
  const cells = page.getByRole('row').filter({ hasText: '林秋' }).getByRole('cell')
  await expect(cells.nth(0)).toContainText(u.username)
  await expect(cells.nth(0)).not.toContainText(/数据部|旧部门/)
  await expect(cells.nth(2)).toContainText('分析员')
  const groups = cells.nth(2).locator(':scope > div')
  await expect(groups).toHaveCount(3)
  await expect(groups.nth(0).locator('span')).toHaveText(['分析员、旧角色（停用）', '数据部'])
  await expect(groups.nth(1).locator('span')).toHaveText(['历史员', '旧部门（停用）'])
  await expect(groups.nth(2).locator('span')).toHaveText(['未分配角色', '研发部'])
  await expect(cells.nth(3)).toHaveText('启用')
  expect(reads).toEqual([])
  await page.screenshot({ path: info.outputPath('user-roles.png') })
})
test('部门限制角色，联合查询、切换、重置和角色成员入口', async ({ page, api }, info) => {
  const { queries } = await users(page, api)
  await page.goto('/admin-users')
  await expect(btn(page, '数据部')).toBeVisible()
  const search = page.getByRole('textbox', { name: '搜索部门' })
  await search.fill('不存在')
  await expect(page.getByText('未找到匹配的部门')).toBeVisible()
  await search.fill('数据')
  await expect(btn(page, '研发部')).toHaveCount(0)
  await expect(btn(page, '数据部')).toBeVisible()
  expect(queries).toHaveLength(1)
  await search.clear()
  await btn(page, '数据部').click()
  await expect.poll(() => queries.at(-1)?.get('department_id')).toBe(dept)
  await page.getByRole('combobox', { name: '角色筛选' }).press('Enter')
  await expect(page.getByRole('option', { name: /研发员/ })).toHaveCount(0)
  await page.getByRole('option', { name: /分析员/ }).click()
  await btn(page, '查询').click()
  await expect
    .poll(() => Object.fromEntries(queries.at(-1)!))
    .toMatchObject({ role_id: role, department_id: dept, page: '1' })
  await expect(page.getByRole('table')).toContainText('林秋')
  await page.screenshot({ path: info.outputPath('users.png') })
  await btn(page, '研发部').click()
  await expect.poll(() => queries.at(-1)?.get('department_id')).toBe('2')
  expect(queries.at(-1)?.has('role_id')).toBe(false)
  await btn(page, '重置').click()
  await expect.poll(() => queries.at(-1)?.has('department_id')).toBe(false)
  expect(queries.at(-1)?.has('role_id')).toBe(false)
  await page.goto('/roles')
  await btn(page.getByRole('row').filter({ hasText: '分析员' }), '查看成员').click()
  await expect(page).toHaveURL(/\/admin-users/)
  await expect
    .poll(() => Object.fromEntries(queries.at(-1)!))
    .toMatchObject({ role_id: role, department_id: dept })
  await expect(page.getByRole('table')).toContainText('林秋')
})
test('开户支持跨页部门与角色、多部门、空角色与禁用保护', async ({ page, api }) => {
  const { s } = await users(page, api)
  for (let i = 1; i <= 100; i++) {
    s.departments.push({ ...unit, id: String(i + 100), name: '科室' + i })
    s.roles.push({ ...job, id: String(i + 300), name: '岗位' + i })
  }
  await page.goto('/admin-users')
  await btn(page, '新增账号').click()
  const d = page.getByRole('dialog')
  await expect(box(d, '数据部')).toBeVisible()
  await expect(box(d, '旧部门（停用）')).toBeDisabled()
  await box(d, '数据部').check()
  await expect(box(d, '旧角色（停用）')).toBeDisabled()
  await box(d, '分析员').check()
  await box(d, '岗位100').check()
  await box(d, '科室100').check()
  await box(d, '设为管理员').check()
  await d.getByPlaceholder('请输入用户名').fill('chenyu')
  await d.getByPlaceholder('请输入姓名').fill('陈雨')
  await d.getByPlaceholder('请输入 11 位手机号').fill('13900000000')
  await d.getByPlaceholder('请输入验证码').fill('K7M3P')
  await btn(d, '创建账号').click()
  await expect(d.locator('code').last()).toHaveText(initial)
  expect(api.count(create)).toBe(1)
  expect(api.body(create)).toEqual({
    username: 'chenyu',
    real_name: '陈雨',
    phone: '13900000000',
    is_admin: true,
    captcha_id: api.lastImage,
    captcha_code: 'K7M3P',
    memberships: [
      { department_id: dept, role_ids: [role, '400'] },
      { department_id: '200', role_ids: [] },
    ],
  })
})
async function saveMemberships(page: Page) {
  const d = page.getByRole('dialog')
  const target = new URL('/api/v1/admin-users/55', page.url()).href
  const [patch] = await Promise.all([
    page.waitForEvent('requestfinished', (r) => r.method() === 'PATCH' && r.url() === target),
    btn(d, '保存').click(),
  ])
  expect((await patch.response())?.status()).toBe(200)
  await expect(btn(d, '保存')).toHaveCount(0)
  await expect(d.getByRole('heading', { name: '账号详情', exact: true })).toBeVisible()
}
test('降权预览只含有效角色，保留停用关系，一次保存资料身份和归属', async ({ page, api }, info) => {
  const { writes } = await users(page, api)
  const d = await edit(page)
  await box(d, '研发部').check()
  await box(d, '研发员').check()
  await box(d, '设为管理员').uncheck()
  const preview = d.getByRole('region', { name: '降权预览' })
  await expect(preview).toContainText('分析员')
  await expect(preview).toContainText('研发员')
  await expect(preview).not.toContainText(/历史员|旧角色/)
  await d.getByLabel('姓名', { exact: true }).fill('林晓')
  await page.setViewportSize({ width: 390, height: 844 })
  await preview.scrollIntoViewIfNeeded()
  await page.screenshot({ path: info.outputPath('preview.png') })
  await saveMemberships(page)
  await expect(d.getByText('部门与角色')).toBeVisible()
  await expect(d.getByText('研发部 · 研发员', { exact: true })).toBeVisible()
  expect(writes).toEqual([
    {
      version: 8,
      is_admin: false,
      real_name: '林晓',
      memberships: expect.arrayContaining([
        { department_id: dept, role_ids: [role, '11'] },
        { department_id: '3', role_ids: ['13'] },
        { department_id: '2', role_ids: ['12'] },
      ]),
    },
  ])
  expect(writes[0]?.memberships).toHaveLength(3)
})
test('资料单改省略归属，退出部门提示关联角色，可取消、可清空', async ({ page, api }) => {
  const { writes } = await users(page, api)
  const d = await edit(page)
  await d.getByLabel('姓名', { exact: true }).fill('林晓')
  await saveMemberships(page)
  await expect(d.getByText('林晓', { exact: true })).toBeVisible()
  await expect(d).toContainText('数据部')
  await expect(d).toContainText('旧部门（停用）')
  await reopen(page)
  expect(writes).toEqual([{ version: 8, real_name: '林晓' }])
  await box(d, '数据部').click()
  const warning = d.getByRole('alert')
  await expect(warning).toContainText('分析员')
  await expect(warning).toContainText('旧角色')
  await btn(d, '保留部门').click()
  await expect(box(d, '数据部')).toBeChecked()
  for (const name of ['数据部', '旧部门（停用）']) {
    await box(d, name).click()
    await btn(d, '确认移除').click()
  }
  await saveMemberships(page)
  await expect(d.getByText('部门与角色')).toBeVisible()
  await expect(d.getByText('未分配部门', { exact: true })).toBeVisible()
  expect(writes.slice(1)).toEqual([{ version: 9, memberships: [] }])
  await btn(d, '关闭').click()
  await expect(page.getByRole('table')).toContainText('林晓')
  await expect(page.getByRole('table')).not.toContainText(/数据部|旧部门/)
})
test('归属冲突后显式重读，旧草稿不会覆盖新关系', async ({ page, api }) => {
  const { s, u, writes } = await users(page, api)
  const d = await edit(page)
  await box(d, '研发部').check()
  s.reject = [409, 'VERSION_CONFLICT']
  await btn(d, '保存').click()
  await expect(btn(d, '保存')).toBeDisabled()
  await expect(d.getByRole('alert')).toContainText('重新加载')
  u.memberships = []
  u.departments = []
  u.version = 16
  await btn(d, '重新加载').click()
  await reopen(page)
  await expect(box(d, '研发部')).not.toBeChecked()
  await expect(box(d, '数据部')).not.toBeChecked()
  expect(writes).toHaveLength(1)
  expect(writes[0]).toEqual({
    version: 8,
    memberships: expect.arrayContaining([
      { department_id: dept, role_ids: [role, '11'] },
      { department_id: '3', role_ids: ['13'] },
      { department_id: '2', role_ids: [] },
    ]),
  })
  expect(writes[0]?.memberships).toHaveLength(3)
  s.reject = undefined
  await box(d, '研发部').check()
  await saveMemberships(page)
  await expect(d.getByText('部门与角色')).toBeVisible()
  await expect(d.getByText('研发部 · 未分配角色', { exact: true })).toBeVisible()
  await expect(d).not.toContainText(/数据部|旧部门/)
  expect(writes).toHaveLength(2)
  expect(writes[1]).toEqual({ version: 16, memberships: [{ department_id: '2', role_ids: [] }] })
})
