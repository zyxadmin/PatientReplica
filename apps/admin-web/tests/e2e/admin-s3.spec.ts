import type { Locator, Page, Route } from '@playwright/test'
import {
  test,
  expect,
  checkStorage,
  create,
  initial,
  failure,
  signupImage,
  type AuthApi,
} from './auth-api'
import type { components } from '../../src/types/generated/openapi'
import { openCreate } from './open-create'

const root = '/api/v1/admin-users'
const button = (area: Page | Locator, name: string) =>
  area.getByRole('button', { name, exact: true })
const role = (area: Page | Locator) => area.getByRole('checkbox', { name: '设为管理员' })
const target: components['schemas']['AdminDetail'] = {
  id: '9007199254740999',
  username: 'staff_one',
  real_name: '林秋',
  phone: '13900000001',
  email: 'lin@example.org',
  status: 1,
  is_admin: false,
  departments: [],
  memberships: [],
  version: 7,
  created_by: null,
  created_by_name: null,
  created_at: '2026-12-01T12:00:00Z',
  updated_at: '2026-12-01T12:00:00Z',
  password_updated_at: '2026-12-01T12:00:00Z',
}
function ok(r: Route, data: unknown) {
  return r.fulfill({ json: { code: 'SUCCESS', message: 'ok', request_id: 'mock_s3', data } })
}
async function directory(page: Page, api: AuthApi, self = false) {
  api.signedIn = true
  const state = {
    user: self
      ? {
          ...target,
          id: api.identity.id,
          real_name: api.identity.real_name,
          username: api.identity.username,
          is_admin: true,
        }
      : { ...target },
    queries: [] as URLSearchParams[],
    reads: 0,
    writes: [] as { path: string; body: unknown }[],
    rejection: undefined as [number, string] | undefined,
  }
  await page.route(
    (url) => url.pathname === root || url.pathname.startsWith(root + '/'),
    async (r) => {
      const request = r.request()
      const { pathname: path, origin, searchParams } = new URL(request.url())
      expect(origin).toBe('http://127.0.0.1:5178')
      if (path === root + '/me/permissions') return r.fallback()
      const item = root + '/' + state.user.id
      if (request.method() === 'GET') {
        if (path === root) {
          state.queries.push(searchParams)
          const {
            id,
            username,
            real_name,
            phone,
            email,
            is_admin,
            status,
            version,
            created_at,
            created_by,
            created_by_name,
          } = state.user
          const row = {
            departments: state.user.memberships.map((m) => ({
              id: m.department_id,
              name: m.department_name,
              status: m.status,
              roles: m.roles,
            })),
            id,
            username,
            real_name,
            phone,
            email,
            is_admin,
            status,
            version,
            created_at,
            created_by,
            created_by_name,
          } satisfies components['schemas']['AdminRow']
          const match =
            !searchParams.has('is_admin') || searchParams.get('is_admin') === String(row.is_admin)
          return ok(r, { items: match ? [row] : [], page: 1, page_size: 10, total: match ? 1 : 0 })
        }
        expect(path).toBe(item)
        state.reads++
        return ok(r, state.user)
      }
      expect(request.method()).toBe('PATCH')
      expect([item, item + '/status']).toContain(path)
      expect(request.headers()['x-csrf-token']).toBe(api.identity.csrf_token)
      expect(request.headers().authorization).toBeUndefined()
      const body = request.postDataJSON()
      state.writes.push({ path, body })
      if (state.rejection) return failure(r, ...state.rejection)
      expect(body.version).toBe(state.user.version)
      if (
        body.email === 'LIN@example.org' &&
        state.user.email === 'lin@example.org' &&
        Object.keys(body).length === 2
      )
        return ok(r, state.user)
      state.user = { ...state.user, ...body, version: state.user.version + 1 }
      return ok(r, state.user)
    },
  )
  await page.goto('/admin-users')
  return state
}
async function openAction(page: Page, name: string) {
  const dialog = page.getByRole('dialog')
  await expect(dialog).toHaveCount(0)
  await button(page.getByRole('table'), name).click()
  await expect(button(dialog, name === '编辑' ? '保存' : '确认' + name)).toBeVisible()
  return dialog
}
async function nextAction(page: Page, name: string) {
  await button(page.getByRole('dialog'), '关闭').click()
  return openAction(page, name)
}

test('身份筛选同时支持 false、true 和重置', async ({ page, api }) => {
  const s = await directory(page, api)
  await expect(page.getByRole('table')).toContainText('未分配角色')
  await button(page, '高级筛选').click()
  for (const [name, value] of [
    ['普通账号', 'false'],
    ['管理员', 'true'],
  ] as const) {
    await page.getByRole('combobox', { name: '账号身份' }).click()
    await page.getByRole('option', { name, exact: true }).click()
    await button(page, '查询').click()
    await expect.poll(() => s.queries.at(-1)?.get('is_admin')).toBe(value)
  }
  await button(page, '重置').click()
  await expect.poll(() => s.queries.at(-1)?.has('is_admin')).toBe(false)
  await expect(page.getByRole('table')).toContainText('未分配角色')
})
test('开户默认普通，显式选择管理员，验证码失败保留选择，初始密码只展示一次', async ({
  page,
  api,
}) => {
  api.signedIn = true
  await page.goto('/health')
  await openCreate(page)
  const dialog = page.getByRole('dialog')
  await expect(role(dialog)).toBeVisible()
  await expect(role(dialog)).not.toBeChecked()
  await role(dialog).check()
  await dialog.getByPlaceholder('请输入用户名').fill('chenyu')
  await dialog.getByPlaceholder('请输入姓名').fill('陈雨')
  await dialog.getByPlaceholder('请输入 11 位手机号').fill('13900000000')
  const code = dialog.getByPlaceholder('请输入验证码')
  await code.fill('K7M3P')
  api.failOnce(create, 400, 'CAPTCHA_INVALID')
  await button(dialog, '创建账号').click()
  await expect.poll(() => api.count(signupImage)).toBe(2)
  await expect(code).toBeEmpty()
  await expect(role(dialog)).toBeChecked()
  await code.fill('ABCDE')
  await button(dialog, '创建账号').click()
  await expect(dialog.locator('code').last()).toHaveText(initial)
  expect(api.body(create)).toEqual({
    username: 'chenyu',
    real_name: '陈雨',
    phone: '13900000000',
    is_admin: true,
    captcha_code: 'ABCDE',
    captcha_id: api.lastImage,
  })
  await checkStorage(page, initial)
  await button(dialog, '我已保存，关闭').click()
  await expect(dialog).toHaveCount(0)
  await button(page, '新增账号').click()
  await expect(role(dialog)).toBeVisible()
  await expect(role(dialog)).not.toBeChecked()
  await expect(page.locator('body')).not.toContainText(initial)
  expect(api.count(create)).toBe(2)
})
test('只提交变更，按最新版本连续授撤身份及独立启停', async ({ page, api }) => {
  const s = await directory(page, api)
  const d = await openAction(page, '编辑')
  await expect(d.getByRole('textbox', { name: '用户名' })).toHaveCount(0)
  await expect(d).toContainText(target.username)
  await expect(button(d, '保存')).toBeDisabled()
  await d.getByLabel('姓名', { exact: true }).fill(' 林晓 ')
  await d.getByLabel('邮箱', { exact: true }).clear()
  await role(d).check()
  await button(d, '保存').click()
  await expect(d).toContainText('林晓')
  await expect(d).toContainText('未填写')
  await expect(d.getByText('管理员', { exact: true })).toBeVisible()
  await nextAction(page, '编辑')
  await role(d).uncheck()
  await button(d, '保存').click()
  await expect(d).toContainText('普通账号')
  await nextAction(page, '停用')
  await button(d, '取消').click()
  expect(s.writes).toHaveLength(2)
  await openAction(page, '停用')
  await button(d, '确认停用').click()
  await nextAction(page, '启用')
  await button(d, '确认启用').click()
  await expect(d.getByText('启用', { exact: true })).toBeVisible()
  const path = root + '/' + target.id
  expect(s.writes).toEqual([
    { path, body: { version: 7, real_name: '林晓', email: null, is_admin: true } },
    { path, body: { version: 8, is_admin: false } },
    { path: path + '/status', body: { version: 9, status: 0 } },
    { path: path + '/status', body: { version: 10, status: 1 } },
  ])
  expect(s.reads).toBe(5)
  await button(d, '关闭').click()
  await expect(page.getByRole('table')).toContainText('林晓')
  await checkStorage(page, target.email!, target.phone)
})
test('操作列使用带图标的紧凑按钮，停用单独强调', async ({ page, api }, info) => {
  await directory(page, api)
  const actions = page.getByRole('table').locator('tbody td:last-child button')
  await expect(actions).toHaveText(['详情', '编辑', '停用'])
  for (const action of await actions.all()) {
    await expect(action.locator('svg')).toBeVisible()
    await expect(action).toHaveCSS('border-top-width', '1px')
    await expect(action).toHaveCSS('border-radius', '6px')
    await expect(action).toHaveCSS('height', '30px')
  }
  const colors = await actions.evaluateAll((nodes) => nodes.map((el) => getComputedStyle(el).color))
  expect(colors[0]).toBe(colors[1])
  expect(colors[0]).not.toBe(colors[2])
  await actions.last().focus()
  await expect(actions.last()).toBeFocused()
  await page.screenshot({ path: info.outputPath('actions.png') })
  await page.setViewportSize({ width: 360, height: 780 })
  await actions.last().scrollIntoViewIfNeeded()
  await expect(actions.last()).toBeInViewport({ ratio: 1 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(360)
})
test('列表过期时提示最新状态，不把停用反转成启用', async ({ page, api }) => {
  const s = await directory(page, api)
  const disable = button(page, '停用')
  await expect(disable).toBeVisible()
  s.user.status = 0
  await disable.click()
  const d = page.getByRole('dialog')
  await expect(d.getByRole('alert')).toContainText('账号状态已变化')
  await expect(d.getByRole('button', { name: /确认停用|确认启用/ })).toHaveCount(0)
  await button(d, '关闭').click()
  await expect(button(page, '启用')).toBeVisible()
  expect(s.writes).toEqual([])
})
test('本人不能停用或撤销管理员身份，但仍能编辑资料', async ({ page, api }) => {
  const s = await directory(page, api, true)
  await expect(button(page, '停用')).toBeDisabled()
  const d = await openAction(page, '编辑')
  await expect(role(d)).toBeChecked()
  await expect(role(d)).toBeDisabled()
  await d.getByLabel('姓名', { exact: true }).fill('方明')
  await button(d, '保存').click()
  await expect(d).toContainText('方明')
  expect(s.writes).toEqual([
    { path: root + '/' + api.identity.id, body: { version: 7, real_name: '方明' } },
  ])
})
for (const [status, code] of [
  [409, 'VERSION_CONFLICT'],
  [409, 'WRITE_CONFLICT'],
  [503, 'DATABASE_UNAVAILABLE'],
] as const) {
  test(code + ' 必须手动重读并重新确认，不能覆盖', async ({ page, api }) => {
    const s = await directory(page, api)
    const changeStatus = code === 'WRITE_CONFLICT'
    s.rejection = [status, code]
    const d = await openAction(page, changeStatus ? '停用' : '编辑')
    if (!changeStatus) await role(d).check()
    await button(d, changeStatus ? '确认停用' : '保存').click()
    await expect(d.getByRole('alert')).toContainText(/刷新|重新加载/)
    await expect(button(d, changeStatus ? '确认停用' : '保存')).toBeDisabled()
    expect(s.reads).toBe(1)
    expect(s.writes).toHaveLength(1)
    s.user = { ...s.user, version: 13, real_name: '新姓名' }
    s.rejection = undefined
    await button(d, '重新加载').click()
    await expect(d).toContainText('新姓名')
    expect(s.writes).toHaveLength(1)
    await nextAction(page, '编辑')
    await role(d).check()
    await button(d, '保存').click()
    await expect(d.getByText('管理员', { exact: true })).toBeVisible()
    expect(s.writes.map((w) => w.body)).toEqual([
      changeStatus ? { version: 7, status: 0 } : { version: 7, is_admin: true },
      { version: 13, is_admin: true },
    ])
  })
}
for (const [code, text] of [
  ['SELF_ADMIN_CHANGE_FORBIDDEN', /本人|自己/],
  ['LAST_ACTIVE_ADMIN', /至少|最后/],
] as const) {
  test(code + ' 显示保护原因且不退出', async ({ page, api }) => {
    const s = await directory(page, api)
    s.rejection = [409, code]
    const d = await openAction(page, '停用')
    await button(d, '确认停用').click()
    await expect(d.getByRole('alert')).toContainText(text)
    await expect(page).toHaveURL('/admin-users')
    expect(s.writes).toHaveLength(1)
  })
}
test('联系方式冲突定位字段，手动修正后再提交', async ({ page, api }) => {
  const s = await directory(page, api)
  const d = await openAction(page, '编辑')
  for (const [field, value, code] of [
    ['手机号', '13900000002', 'PHONE_CONFLICT'],
    ['邮箱', 'other@example.org', 'EMAIL_CONFLICT'],
  ] as const) {
    s.rejection = [409, code]
    await d.getByLabel(field, { exact: true }).fill(value)
    await button(d, '保存').click()
    const input = d.getByLabel(field, { exact: true })
    const item = d.locator('.el-form-item').filter({ has: page.getByLabel(field, { exact: true }) })
    await expect(item.getByText(new RegExp(field + '.*已被使用'))).toBeVisible()
    await expect(input).toBeVisible()
    await expect(d.getByLabel(field, { exact: true })).toHaveValue(value)
  }
  s.rejection = undefined
  await button(d, '保存').click()
  await expect(d).toContainText('13900000002')
  expect(s.writes).toHaveLength(3)
  expect(s.writes.at(-1)?.body).toEqual({
    version: 7,
    phone: '13900000002',
    email: 'other@example.org',
  })
})
for (const status of [401, 403]) {
  test('写入拒绝 ' + status + ' 清理详情及敏感资料', async ({ page, api }) => {
    const s = await directory(page, api)
    const d = await openAction(page, '停用')
    s.rejection = [status, status === 401 ? 'AUTH_UNAUTHORIZED' : 'AUTH_FORBIDDEN']
    api.reply.set('GET ' + root + '/me/permissions', (r) =>
      ok(r, { is_admin: false, permissions: [] }),
    )
    await button(d, '确认停用').click()
    if (status === 401) await expect(page).toHaveURL('/login')
    else await expect(page.getByText('暂无访问权限')).toBeVisible()
    await expect(d).toHaveCount(0)
    await expect(page.locator('body')).not.toContainText(target.phone)
    expect(s.writes).toHaveLength(1)
  })
}

test('普通身份直达账号管理不发目录和开户请求', async ({ page, api }) => {
  api.reply.set('GET ' + root + '/me/permissions', (r) =>
    ok(r, { is_admin: false, permissions: [] }),
  )
  const s = await directory(page, api)
  await expect(page.getByText('暂无访问权限')).toBeVisible()
  await expect(page.getByRole('navigation', { name: '主导航' })).not.toContainText(
    /管理员管理|账号管理/,
  )
  await expect(button(page, '新增账号')).toHaveCount(0)
  expect([
    s.queries.length,
    s.reads,
    s.writes.length,
    api.count(signupImage),
    api.count(create),
  ]).toEqual([0, 0, 0, 0, 0])
})
test('启停请求进行中禁用重复确认，成功后列表刷新失败只重查', async ({ page, api }) => {
  const s = await directory(page, api)
  const d = await openAction(page, '停用')
  let release!: () => void
  const delayed = new Promise<void>((resolve) => {
    release = resolve
  })
  let sent = 0
  await page.route('**/admin-users/' + target.id + '/status', async (r) => {
    sent++
    await delayed
    await r.fallback()
  })
  await page.route(
    (url) => url.pathname === root,
    (r) => failure(r, 503, 'DATABASE_UNAVAILABLE'),
    { times: 1 },
  )
  const submit = button(d, '确认停用')
  try {
    await submit.click()
    await expect.poll(() => sent).toBe(1)
    await expect(submit).toBeDisabled()
    await page.keyboard.press('Escape')
    await expect(d).toBeVisible()
  } finally {
    release()
  }
  await expect(d.getByText('禁用', { exact: true })).toBeVisible()
  await button(d, '关闭').click()
  await expect(page.getByRole('alert')).toContainText('查询失败')
  await button(page, '重试').click()
  await expect(page.getByRole('table')).toContainText('禁用')
  expect(sent).toBe(1)
  expect(s.writes).toHaveLength(1)
})

test('开户 503 提醒先按用户名核实，核实未创建后使用新验证码', async ({ page, api }) => {
  api.signedIn = true
  api.failOnce(create, 503, 'DATABASE_UNAVAILABLE')
  const lookups: string[] = []
  await page.route(
    (url) => url.pathname === root && !!url.search,
    async (r) => {
      expect(r.request().method()).toBe('GET')
      lookups.push(new URL(r.request().url()).searchParams.get('username') ?? '')
      await ok(r, { items: [], total: 0, page: 1, page_size: 10 })
    },
  )
  await page.goto('/admin-users')
  const d = page.getByRole('dialog')
  async function submit() {
    await button(page, '新增账号').click()
    await d.getByPlaceholder('请输入用户名').fill('chenyu')
    await d.getByPlaceholder('请输入姓名').fill('陈雨')
    await d.getByPlaceholder('请输入 11 位手机号').fill('13900000000')
    await expect(d.getByAltText('开户验证码')).toBeVisible()
    await d.getByPlaceholder('请输入验证码').fill('K7M3P')
    await button(d, '创建账号').click()
  }
  await submit()
  const alert = d.getByRole('alert')
  await expect(alert).toContainText(/结果.*(未知|无法确认|不确定)/)
  await expect(alert).toContainText(/用户名.*(查询|核实|确认)/)
  await expect(button(d, '创建账号')).toBeDisabled()
  const first = api.lastImage
  await button(d, '取消').click()
  await expect(d).toHaveCount(0)
  await page.getByLabel('用户名', { exact: true }).fill('chenyu')
  await button(page, '查询').click()
  await expect.poll(() => lookups.at(-1)).toBe('chenyu')
  await expect(page.getByText(/未找到匹配/)).toBeVisible()
  expect(api.count(create)).toBe(1)
  expect(api.count(signupImage)).toBe(1)
  await submit()
  await expect(d.locator('code').last()).toHaveText(initial)
  expect(api.lastImage).not.toBe(first)
  expect(api.body(create)).toMatchObject({
    username: 'chenyu',
    is_admin: false,
    captcha_id: api.lastImage,
  })
  expect(api.count(create)).toBe(2)
})
test('邮箱经服务端规范化后未实际改变，回显并沿用返回版本', async ({ page, api }) => {
  const s = await directory(page, api)
  const d = await openAction(page, '编辑')
  await d.getByLabel('邮箱', { exact: true }).fill('LIN@example.org')
  await button(d, '保存').click()
  await expect(d.getByText('lin@example.org', { exact: true })).toBeVisible()
  await nextAction(page, '编辑')
  await expect(d.getByLabel('邮箱', { exact: true })).toHaveValue('lin@example.org')
  await d.getByLabel('姓名', { exact: true }).fill('林晓')
  await button(d, '保存').click()
  await expect(d).toContainText('林晓')
  expect(s.reads).toBe(2)
  expect(s.writes.map((w) => w.body)).toEqual([
    { version: 7, email: 'LIN@example.org' },
    { version: 7, real_name: '林晓' },
  ])
})
