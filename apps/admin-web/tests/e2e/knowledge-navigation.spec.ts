import { test, expect } from './auth-api'
import { btn, ok, type S } from './directory-api'
import type { Page } from '@playwright/test'

const sourcePath = '/knowledge/sources'
const nav = (page: Page) => page.getByRole('navigation', { name: '主导航' })

test('管理员保留两个占位，菜单和分组搜索均以数据源管理为首项', async ({ page, api }) => {
  api.signedIn = true
  await page.goto('/health')
  const menu = nav(page)
  await expect(btn(menu, '知识库管理')).toBeVisible()
  await btn(menu, '知识库管理').press('Enter')
  const titles = ['数据源管理', '文献检索', '采集任务', '医疗资料库']
  await expect(menu.getByRole('link')).toHaveText([...titles, '系统状态'])
  await expect(menu.getByRole('link', { name: '文献检索', exact: true })).toHaveAttribute(
    'href',
    '/knowledge/literature',
  )
  const field = menu.getByRole('searchbox', { name: '搜索菜单' })
  await field.fill('知识库管理')
  await expect(menu.getByRole('link')).toHaveText(titles)
  await field.press('Escape')
  await field.fill('召回测试')
  await expect(menu.getByRole('status')).toHaveText('未找到匹配的菜单')
  await field.fill('文档入库与切片')
  await expect(menu.getByRole('status')).toHaveText('未找到匹配的菜单')
})

// 拦截业务读取并模拟断网，不伪造成功列表。
test('数据源读取失败只重读，不误报空列表，不触发写入或外发', async ({ page, api }) => {
  api.signedIn = true
  const calls: string[] = []
  await page.goto('/health')
  const field = nav(page).getByRole('searchbox', { name: '搜索菜单' })
  await field.fill('数据源管理')
  const link = nav(page).getByRole('link', { name: '数据源管理' })
  await expect(link).toHaveAttribute('href', sourcePath)
  await page.route('**/api/v1/literature-sources**', (route) => {
    const request = route.request()
    const url = new URL(request.url())
    expect(url.origin).toBe('http://127.0.0.1:5178')
    expect(url.search).toBe('')
    expect(request.postData()).toBeNull()
    expect(request.headers()['x-csrf-token']).toBeUndefined()
    calls.push(request.method() + ' ' + url.pathname)
    return route.abort('failed')
  })
  await field.press('Enter')
  await expect(page).toHaveURL(sourcePath)
  await expect(page).toHaveTitle('数据源管理 · PatientReplica')
  const main = page.getByRole('main')
  const retry = btn(main, '重试')
  await expect(retry).toBeVisible()
  await expect(main.getByRole('alert')).toContainText(/失败|网络|无法/)
  expect(calls).toEqual(['GET /api/v1/literature-sources'])
  const first = calls[0]
  await retry.click()
  await expect.poll(() => calls).toEqual([first, first])
  await page.reload()
  await expect(retry).toBeVisible()
  await expect(nav(page).getByRole('link', { name: '数据源管理' })).toHaveAttribute(
    'aria-current',
    'page',
  )
  await expect(main).not.toContainText(/敬请期待|暂无数据源|页面不存在/)
  expect(calls).toEqual([first, first, first])
})

test('无业务授权时不读取配置、不发写入或测试请求', async ({ page, api }) => {
  api.signedIn = true
  const grants: S['MyPermissions'] = { is_admin: false, permissions: [] }
  api.reply.set('GET /api/v1/admin-users/me/permissions', (route) => ok(route, grants))
  // auth-api 对未约定的业务接口和跨源请求直接报错。
  await page.goto(sourcePath)
  await expect(page.getByRole('heading', { name: '暂无访问权限' })).toBeVisible()
  expect([...api.calls.keys()].sort()).toEqual([
    'GET /api/v1/admin-users/me/permissions',
    'GET /api/v1/sessions/current',
  ])
})
