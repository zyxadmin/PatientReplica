import type { Page, Route } from '@playwright/test'
import { checkStorage, create, expect, failure, initial, test } from './auth-api'

test.use({ timezoneId: 'Asia/Shanghai' })
const root = '/api/v1/admin-users'
const row = {
  id: '9007199254740999',
  username: 'staff_one',
  is_admin: false,
  departments: [],
  version: 3,
  real_name: '林秋',
  phone: '13900000001',
  email: 'lin+qa@example.org',
  status: 0,
  created_by: '9007199254740997',
  created_by_name: '林老师',
  created_at: '2026-12-16T16:00:00Z',
}
const detail = {
  memberships: [],
  ...row,
  updated_at: '2026-12-17T01:12:00Z',
  password_updated_at: '2026-12-17T02:14:00Z',
}
const options = Array.from({ length: 11 }, (_, i) => ({
  id: i === 10 ? row.created_by : String(i + 1),
  real_name: i === 10 ? '林老师' : '林' + i,
  username: 'owner' + i,
}))
function ok(route: Route, data: unknown) {
  return route.fulfill({ json: { code: 'SUCCESS', message: 'ok', data, request_id: 'test_1' } })
}
async function mock(page: Page) {
  const lists: URLSearchParams[] = [],
    searches: URLSearchParams[] = [],
    details: string[] = []
  const state = {
    lists,
    searches,
    details,
    listError: 0,
    detailError: 0,
    optionError: 0,
    empty: false,
    created: false,
  }
  await page.route(
    (url) => url.origin === 'http://127.0.0.1:5178' && url.pathname.startsWith(root),
    async (route) => {
      const req = route.request()
      if (new URL(req.url()).pathname === root + '/me/permissions') return route.fallback()
      if (req.method() === 'POST' && new URL(req.url()).pathname === root) return route.fallback()
      expect(req.method()).toBe('GET')
      expect(req.headers()['x-csrf-token']).toBeUndefined()
      expect(req.headers().authorization).toBeUndefined()
      const { pathname, searchParams: q } = new URL(req.url())
      const page = Number(q.get('page') ?? 1),
        page_size = Number(q.get('page_size') ?? 10)
      expect(page_size).toBeLessThanOrEqual(20)
      if (pathname === root) {
        lists.push(q)
        if (state.listError)
          return failure(
            route,
            state.listError,
            state.listError === 401 ? 'AUTH_UNAUTHORIZED' : 'DATABASE_UNAVAILABLE',
          )
        const total = state.empty ? 0 : state.created ? 22 : 21
        const items = Array.from(
          { length: Math.min(page_size, total - (page - 1) * page_size) },
          (_, i) =>
            i === 0
              ? row
              : {
                  ...row,
                  id: String(page * 100 + i),
                  username: 'staff' + i,
                  real_name: '测试' + page + '-' + i,
                  email: null,
                  status: 1,
                },
        )
        if (state.created && page === 1) {
          items[0] = {
            ...row,
            id: '21',
            username: 'chenyu',
            real_name: '陈雨',
            phone: '13900000000',
            email: null,
            status: 1,
          }
        }
        return ok(route, { items, total, page, page_size })
      }
      if (pathname === root + '/options') {
        searches.push(q)
        if (state.optionError) return failure(route, state.optionError, 'AUTH_UNAUTHORIZED')
        return ok(route, {
          items: options.slice((page - 1) * page_size, page * page_size),
          total: options.length,
          page,
          page_size,
        })
      }
      details.push(pathname)
      expect(pathname).toBe(root + '/' + row.id)
      expect(q.size).toBe(0)
      if (state.detailError)
        return failure(
          route,
          state.detailError,
          state.detailError === 401 ? 'AUTH_UNAUTHORIZED' : 'ADMIN_USER_NOT_FOUND',
        )
      return ok(route, detail)
    },
  )
  return state
}
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const field = (page: Page, name: string) => page.getByLabel(name, { exact: true })
const query = (page: Page) => button(page, '查询').click()
const firstDetail = (page: Page) => button(page, '详情').first()
const defaults = { page: '1', page_size: '10', sort_by: 'created_at', sort_order: 'desc' }
test('匿名直接访问返回登录，不加载管理员', async ({ page }) => {
  const state = await mock(page)
  await page.goto('/admin-users')
  await expect(page).toHaveURL(/\/login$/)
  expect([...state.lists, ...state.searches, ...state.details]).toEqual([])
})
test('登录导航，组合查询、翻页、详情与重置', async ({ page, api }) => {
  api.signedIn = true
  const { lists, searches, details } = await mock(page)
  await page.goto('/health')
  await page.getByRole('button', { name: '系统管理' }).click()
  await page.getByRole('link', { name: '管理员管理' }).click()
  await expect(page).toHaveURL(/\/admin-users$/)
  const table = page.getByRole('table').last()
  await expect(table).toContainText(row.email)
  await expect(table).toContainText(row.phone)
  await expect(table).toContainText('禁用')
  await expect(table).toContainText('启用')
  expect(Object.fromEntries(lists[0]!)).toEqual(defaults)
  await field(page, '用户名').fill('staff')
  await field(page, '真实姓名').fill('林')
  await button(page, '高级筛选').click()
  await field(page, '手机号').fill(row.phone)
  await field(page, '邮箱').fill(row.email)
  const status = page.getByRole('combobox', { name: '账号状态' })
  await status.press('Enter')
  await page.getByRole('option', { name: '禁用' }).click()
  await field(page, '开始日期').fill('2026-12-17')
  await field(page, '开始日期').press('Enter')
  await field(page, '结束日期').fill('2026-12-17')
  await field(page, '结束日期').press('Enter')
  const owner = page.getByRole('combobox', { name: '创建人' })
  await owner.click()
  await owner.fill('林')
  await expect.poll(() => searches.at(-1)?.get('keyword')).toBe('林')
  await button(page, '加载更多').click()
  await page.getByRole('option', { name: /owner10/ }).click()
  expect(searches.at(-1)?.get('page')).toBe('2')
  expect(searches.at(-1)?.get('keyword')).toBe('林')
  expect(lists).toHaveLength(1)
  await query(page)
  const filters = {
    ...defaults,
    username: 'staff',
    real_name: '林',
    phone: row.phone,
    email: row.email,
    status: '0',
    created_by: row.created_by,
    created_at_start: '2026-12-16T16:00:00.000Z',
    created_at_end: '2026-12-17T16:00:00.000Z',
  }
  await expect.poll(() => Object.fromEntries(lists.at(-1)!)).toEqual(filters)
  await field(page, '用户名').fill('未提交')
  await button(page, '下一页').click()
  await expect.poll(() => Object.fromEntries(lists.at(-1)!)).toEqual({ ...filters, page: '2' })
  await expect(table).toContainText('测试2-1')
  await firstDetail(page).click()
  const dialog = page.getByRole('dialog', { name: '账号详情' })
  for (const text of [
    row.real_name,
    row.username,
    '禁用',
    row.id,
    row.phone,
    row.email,
    row.created_by_name,
    row.created_by,
    '2026-12-17 00:00:00',
    '09:12:00',
    '10:14:00',
  ])
    await expect(dialog).toContainText(text)
  expect(details).toEqual([root + '/' + row.id])
  await page.keyboard.press('Escape')
  await expect(dialog).not.toBeVisible()
  await expect(firstDetail(page)).toBeFocused()
  await expect(field(page, '用户名')).toHaveValue('未提交')
  await expect(page.getByText(/第\s*2\s*页/)).toBeVisible()
  await expect(table).toContainText('测试2-1')
  expect(lists).toHaveLength(3)
  await checkStorage(page, row.email, row.phone, row.id, row.created_by)
  await button(page, '用户名排序').click()
  await expect
    .poll(() => Object.fromEntries(lists.at(-1)!))
    .toEqual({ ...filters, sort_by: 'username', sort_order: 'asc' })
  await page.getByRole('combobox', { name: '每页条数' }).press('Enter')
  await page.getByRole('option', { name: '20 条 / 页' }).click()
  await expect.poll(() => lists.at(-1)?.get('page_size')).toBe('20')
  await expect(button(page, '详情')).toHaveCount(20)
  await button(page, '重置').click()
  await expect.poll(() => Object.fromEntries(lists.at(-1)!)).toEqual(defaults)
  await expect(field(page, '手机号')).toHaveValue('')
  await status.press('Enter')
  await expect(page.getByRole('option', { name: '全部状态' })).toHaveAttribute(
    'aria-selected',
    'true',
  )
})
async function submitAccount(page: Page) {
  await button(page, '新增账号').click()
  const dialog = page.getByRole('dialog')
  await dialog.getByPlaceholder('请输入用户名').fill('chenyu')
  await dialog.getByPlaceholder('请输入姓名').fill('陈雨')
  await dialog.getByPlaceholder('请输入 11 位手机号').fill('13900000000')
  await dialog.getByPlaceholder('请输入验证码').fill('R5T7K')
  await button(page, '创建账号').click()
}

test('保存初始密码后仅刷新一次，回到首页并沿用已提交条件、排序和每页条数', async ({
  page,
  api,
}) => {
  api.signedIn = true
  const state = await mock(page)
  await page.goto('/admin-users')
  await field(page, '用户名').fill('e')
  await query(page)
  await button(page, '用户名排序').click()
  await page.getByRole('combobox', { name: '每页条数' }).press('Enter')
  await page.getByRole('option', { name: '20 条 / 页' }).click()
  await expect(button(page, '详情')).toHaveCount(20)
  await button(page, '下一页').click()
  await expect(button(page, '详情')).toHaveCount(1)
  await field(page, '用户名').fill('未提交')
  const before = state.lists.length
  await submitAccount(page)
  await expect(page.getByRole('dialog')).toContainText(initial)
  state.created = true
  expect(state.lists).toHaveLength(before)
  await button(page, '我已保存，关闭').click()
  await expect(page.getByRole('table')).toContainText('chenyu')
  await expect(page.getByText('共 22 条')).toBeVisible()
  expect(state.lists).toHaveLength(before + 1)
  expect(Object.fromEntries(state.lists.at(-1)!)).toEqual({
    page: '1',
    page_size: '20',
    username: 'e',
    sort_by: 'username',
    sort_order: 'asc',
  })
  await expect(field(page, '用户名')).toHaveValue('未提交')
  expect(api.count(create)).toBe(1)
})

test('取消开户或创建失败后关闭，不刷新管理员列表', async ({ page, api }) => {
  api.signedIn = true
  const state = await mock(page)
  await page.goto('/admin-users')
  await expect(firstDetail(page)).toBeVisible()
  await button(page, '新增账号').click()
  await button(page, '取消').click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  expect(state.lists).toHaveLength(1)
  api.failOnce(create, 400, 'CAPTCHA_INVALID')
  await submitAccount(page)
  await expect(page.getByText(/验证码有误/)).toBeVisible()
  await button(page, '取消').click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(button(page, '新增账号')).toBeFocused()
  expect(state.lists).toHaveLength(1)
  expect(api.count(create)).toBe(1)
})

test('详情在桌面和窄屏居中，关闭后返回列表', async ({ page, api }) => {
  api.signedIn = true
  await mock(page)
  await page.goto('/admin-users')
  await firstDetail(page).click()
  const dialog = page.getByRole('dialog', { name: '账号详情' })
  await expect(dialog).toContainText(row.email)
  const close = dialog.getByRole('button', { name: '关闭', exact: true })
  for (const width of [1280, 360]) {
    await page.setViewportSize({ width, height: 640 })
    await expect
      .poll(async () =>
        dialog.locator('.app-dialog').evaluate((el) => {
          const box = el.getBoundingClientRect()
          return Math.max(
            Math.abs(box.left + box.right - innerWidth),
            Math.abs(box.top + box.bottom - innerHeight),
          )
        }),
      )
      .toBeLessThan(4)
    await expect(close).toBeInViewport({ ratio: 1 })
  }
  await close.click()
  await expect(dialog).toHaveCount(0)
  await expect(firstDetail(page)).toBeFocused()
})
test('失败可重试、详情不存在、空记录与无匹配', async ({ page, api }) => {
  api.signedIn = true
  const state = await mock(page)
  state.listError = 503
  await page.goto('/admin-users')
  await expect(page.getByText(/加载失败|查询失败/)).toBeVisible()
  await expect(page.getByText(/暂无|无匹配/)).toHaveCount(0)
  state.listError = 0
  await button(page, '重试').click()
  state.detailError = 404
  await firstDetail(page).click()
  await expect(page.getByRole('dialog')).toContainText('不存在')
  await page.keyboard.press('Escape')
  state.empty = true
  await query(page)
  await expect(page.getByText('暂无管理员')).toBeVisible()
  await field(page, '用户名').fill('missing')
  await query(page)
  await expect(page.getByText(/未找到匹配/)).toBeVisible()
  await expect(field(page, '用户名')).toHaveValue('missing')
})
for (const target of ['列表', '详情', '创建人']) {
  test(target + '会话失效后清除资料', async ({ page, api }) => {
    api.signedIn = true
    const state = await mock(page)
    await page.goto('/admin-users')
    await expect(page.getByText(row.email, { exact: true })).toBeVisible()
    api.signedIn = false
    if (target === '详情') {
      state.detailError = 401
      await firstDetail(page).click()
    } else if (target === '创建人') {
      state.optionError = 401
      await button(page, '高级筛选').click()
      await page.getByRole('combobox', { name: '创建人' }).click()
    } else {
      state.listError = 401
      await query(page)
    }
    await expect(page).toHaveURL(/\/login$/)
    await expect(page.getByText(/登录已失效/)).toBeVisible()
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await expect(page.locator('body')).not.toContainText(row.phone)
    await expect(page.locator('body')).not.toContainText(row.email)
    await checkStorage(page, row.email, row.phone, row.id)
  })
}
