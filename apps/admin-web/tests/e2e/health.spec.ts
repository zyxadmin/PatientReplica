import type { Page } from '@playwright/test'
import { expect, test } from './auth-api'
test.beforeEach(async ({ api }) => {
  api.signedIn = true
})

async function mockHealthy(page: Page) {
  await page.route('**/api/v1/health/live', (route) =>
    route.fulfill({
      json: { code: 'SUCCESS', message: 'ok', request_id: 'live_1', data: { status: 'ok' } },
    }),
  )
  await page.route('**/api/v1/health/ready', (route) =>
    route.fulfill({
      json: {
        code: 'SUCCESS',
        message: 'ok',
        request_id: 'ready_1',
        data: { status: 'ready', database: 'ok' },
      },
    }),
  )
}

test('区分未就绪和网络错误，重试后恢复', async ({ page }) => {
  await mockHealthy(page)
  await page.route('**/api/v1/health/live', (route) => route.abort(), { times: 1 })
  await page.route(
    '**/api/v1/health/ready',
    (route) =>
      route.fulfill({
        status: 503,
        json: {
          code: 'DATABASE_UNAVAILABLE',
          message: 'private',
          request_id: 'failed_1',
          data: null,
        },
      }),
    { times: 1 },
  )
  await page.goto('/health')
  await expect(page).toHaveURL(/\/health$/)
  await expect(page.getByText('数据库未就绪')).toBeVisible()
  await expect(page.getByText('连接失败，请检查网络或服务地址')).toBeVisible()
  await expect(page.getByText('private')).toHaveCount(0)
  await expect(page.getByText('failed_1')).toBeVisible()
  const retry = page.getByRole('button', { name: '重新检查' })
  await retry.focus()
  await page.keyboard.press('Enter')
  await expect(page.getByText('数据库已就绪')).toBeVisible()
  await expect(page.getByText('服务运行正常')).toBeVisible()
  await expect(page.getByText('failed_1')).toHaveCount(0)
})

test('独立显示检查结果，等待期间禁止重复发起', async ({ page }) => {
  await mockHealthy(page)
  let release!: () => void
  const gate = new Promise<void>((resolve) => {
    release = resolve
  })
  await page.route(
    '**/api/v1/health/ready',
    async (route) => {
      await gate
      await route.fallback()
    },
    { times: 1 },
  )
  await page.goto('/health')
  try {
    await expect(page.getByText('服务运行正常')).toBeVisible()
    await expect(page.getByRole('button', { name: '检查中' })).toBeDisabled()
    await expect(page.getByText('数据库已就绪')).toHaveCount(0)
  } finally {
    release()
  }
  await expect(page.getByText('数据库已就绪')).toBeVisible()
})

test('未知路由、侧栏、键盘弹层与主题', async ({ page }) => {
  await mockHealthy(page)
  await page.goto('/missing')
  await expect(page.getByRole('heading', { name: '页面不存在' })).toBeVisible()
  await page.getByRole('button', { name: '收起侧栏' }).click()
  await page.getByText('返回系统状态').click()
  await expect(page.getByRole('button', { name: '展开侧栏' })).toBeVisible()
  await expect(page).toHaveURL(/\/health$/)
  await page.reload()
  await expect(page.getByText('数据库已就绪')).toBeVisible()
  await expect(page.getByText('检查说明')).toHaveCount(0)
  const help = page.getByRole('button', { name: '帮助' })
  await help.hover()
  await expect(page.getByRole('tooltip').filter({ hasText: '帮助' })).toBeVisible()
  await help.focus()
  await page.keyboard.press('Tab')
  const account = page.getByRole('button', { name: '方宁，用户菜单' })
  await expect(account).toBeFocused()
  await expect(page.getByRole('button', { name: '设置' })).toHaveCount(0)
  await page.keyboard.press('Enter')
  const menu = page.getByRole('menu')
  await expect(menu.getByText('fang_ning')).toBeVisible()
  const items = menu.getByRole('menuitem')
  await expect(items).toHaveText(['个人资料', '修改密码', '退出登录'])
  for (const item of await items.all()) {
    await expect(item).toBeEnabled()
  }
  const logout = page.getByRole('menuitem', { name: /退出登录/ })
  await expect(logout).toBeVisible()
  await expect(logout).toBeEnabled()
  await page.keyboard.press('Escape')
  await expect(logout).toBeHidden()
  await expect(account).toBeFocused()
  await page.keyboard.press('Tab')
  const retry = page.getByRole('button', { name: '重新检查' })
  await expect(retry).toBeFocused()
  await expect(retry).toHaveCSS('outline-style', 'solid')
  await expect(retry).toHaveCSS('border-radius', '8px')
  await retry.hover()
  await expect(retry).toHaveCSS('background-color', 'rgb(7, 89, 133)')
})

test('桌面与窄屏仅表格内部横向滚动', async ({ page }) => {
  await mockHealthy(page)
  await page.goto('/health')
  await expect(page.getByText('数据库已就绪')).toBeVisible()
  for (const width of [1440, 1280, 1024, 800, 390, 320]) {
    await page.setViewportSize({ width, height: 800 })
    const nav = page.getByRole('navigation', { name: width >= 768 ? '主导航' : '移动导航' })
    if (width >= 768) await nav.getByRole('button', { name: '系统管理' }).click()
    await expect(nav.getByRole('link')).toHaveText([
      '操作日志',
      '管理员管理',
      '部门管理',
      '角色管理',
      '系统状态',
    ])
    if (width >= 768) await nav.getByRole('button', { name: '系统管理' }).press('Escape')
    await expect(page.getByRole('button', { name: '重新检查' })).toBeInViewport()
    const account = page.getByRole('button', { name: '方宁，用户菜单' })
    await expect(account).toBeInViewport({ ratio: 1 })
    await expect(account.getByText('方宁')).toBeVisible({ visible: width >= 768 })
    await expect(page.getByRole('banner')).toHaveCSS('height', '56px')
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width)
  }
})

test('切换主题、刷新记忆和用户菜单', async ({ page }) => {
  await mockHealthy(page)
  await page.goto('/health')
  const dark = page.getByRole('button', { name: '切换到暗色主题' })
  await dark.click()
  await page.reload()
  await expect(page.locator('body')).toHaveCSS('background-color', 'rgb(14, 21, 33)')
  await expect(page.getByRole('banner')).toHaveCSS('background-color', 'rgb(24, 35, 50)')
  await page.getByRole('button', { name: '方宁，用户菜单' }).click()
  const menu = page.getByRole('menu')
  await expect(menu).toHaveCSS('background-color', 'rgb(24, 35, 50)')
  await page.getByRole('heading', { name: '系统状态' }).click()
  await expect(menu).toBeHidden()
  await page.getByRole('button', { name: '切换到亮色主题' }).click()
  await page.reload()
  await expect(dark).toBeVisible()
  await expect(page.locator('body')).toHaveCSS('background-color', 'rgb(244, 246, 249)')
})

test('通知图标仅在有未读消息时显示红点', async ({ page }) => {
  await mockHealthy(page)
  await page.goto('/health')
  const bell = page.getByRole('button', { name: /通知/ })
  const dot = bell.locator('.unread')
  await expect(bell).toHaveAccessibleName('通知')
  await expect(dot).toHaveCount(0)
  // 当前没有通知接口，从开发服务器加载页面正在使用的 Pinia 模块。
  const setUnread = (value: boolean) =>
    page.evaluate(async (unread) => {
      const path = '/src/stores/useLayoutStore.ts'
      const { useLayoutStore }: typeof import('@/stores/useLayoutStore') = await import(path)
      useLayoutStore().hasUnread = unread
    }, value)
  await setUnread(true)
  await expect(bell).toHaveAccessibleName('通知，有未读消息')
  await expect(dot).toBeVisible()
  await expect(dot).toHaveCSS('background-color', 'rgb(220, 38, 38)')
  await setUnread(false)
  await expect(dot).toHaveCount(0)
})

test('演示头像仅使用预设图片，刷新沿用，缓存失效时重新选择', async ({ page }) => {
  await mockHealthy(page)
  const key = 'patient-replica.admin.demo-avatar'
  await page.goto('/health')
  const image = page.getByRole('button', { name: '方宁，用户菜单' }).locator('img')
  await expect(image).toHaveAttribute('src', /\/(penguin|red-panda|sea-otter|snowy-owl)\.png$/)
  await expect(image).toHaveCSS('width', '32px')
  await expect(image).toHaveCSS('height', '32px')
  await expect
    .poll(() => image.evaluate((img) => img instanceof HTMLImageElement && img.naturalWidth > 0))
    .toBe(true)
  const previous = await page.evaluate((k) => sessionStorage.getItem(k), key)
  expect(previous).toBeTruthy()
  await page.reload()
  await expect(image).toHaveAttribute('src', '/src/assets/avatars/' + previous + '.png')
  await page.evaluate((k) => sessionStorage.setItem(k, '../../invalid'), key)
  await page.reload()
  await expect(image).toBeVisible()
  expect(await page.evaluate((k) => sessionStorage.getItem(k), key)).toMatch(
    /^(penguin|red-panda|sea-otter|snowy-owl)$/,
  )
})
