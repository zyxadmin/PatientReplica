import { test, expect } from './auth-api'
const targets = [
  ['模型中心', '模型训练', '/models/training'],
  ['模型中心', '模型评估', '/models/evaluation'],
  ['模型中心', '模型管理', '/models/management'],
  ['知识库管理', '医疗资料库', '/knowledge/bases'],
  ['知识库管理', '采集任务', '/knowledge/tasks'],
] as const
test('新增分组位置、未开放的数据入口和五项独立占位路由', async ({ page, api }, info) => {
  api.signedIn = true
  await page.goto('/health')
  const nav = page.getByRole('navigation', { name: '主导航' })
  await expect(nav.locator('a:visible,button:visible')).toHaveText([
    '系统管理',
    '数据中心',
    '模型中心',
    '知识库管理',
    '系统状态',
  ])
  await nav.getByRole('button', { name: '数据中心' }).click()
  await expect(nav.getByRole('link', { name: '医疗机构' })).toHaveAttribute(
    'href',
    '/medical-institutions',
  )
  await expect(nav.getByRole('link', { name: '原始数据管理' })).toHaveAttribute('href', '/ods')
  for (const name of ['数据清洗', '数据集管理']) {
    await expect(nav.getByRole('button', { name })).toBeDisabled()
  }
  await expect(page).toHaveURL(/\/health$/)
  for (const [group, title, path] of targets) {
    const parent = nav.getByRole('button', { name: group, exact: true })
    if ((await parent.getAttribute('aria-expanded')) !== 'true') await parent.press('Enter')
    const link = nav.getByRole('link', { name: title, exact: true })
    await expect(link).toBeVisible()
    await link.click()
    await expect(page).toHaveURL(path)
    await expect(page).toHaveTitle(title + ' · PatientReplica')
    await expect(page.getByRole('heading', { name: title, exact: true })).toBeVisible()
    await expect(page.getByText('敬请期待', { exact: true })).toBeVisible()
    await expect(link).toHaveAttribute('aria-current', 'page')
  }
  await page.reload()
  await expect(nav.getByRole('link', { name: '采集任务' })).toHaveAttribute('aria-current', 'page')
  await page.screenshot({ path: info.outputPath('sidebar.png') })
  const system = nav.getByRole('button', { name: '系统管理' })
  await system.click()
  await expect(nav.getByRole('link')).toHaveText([
    '操作日志',
    '管理员管理',
    '部门管理',
    '角色管理',
    '系统状态',
  ])
  await nav.getByRole('link', { name: '操作日志' }).click()
  await expect(page).toHaveURL('/operation-logs')
  await page.reload()
  await expect(system).toHaveAttribute('aria-expanded', 'true')
  await expect(nav.getByRole('link', { name: '操作日志' })).toHaveAttribute('aria-current', 'page')
})
test('折叠侧栏与移动端均可访问，弹出菜单可退出', async ({ page, api }, info) => {
  api.signedIn = true
  await page.goto('/models/training')
  await page.getByRole('button', { name: '收起侧栏' }).click()
  for (const width of [1280, 800, 390, 320]) {
    await page.setViewportSize({ width, height: 720 })
    const nav = page.getByRole('navigation', { name: width >= 768 ? '主导航' : '移动导航' })
    const parent = nav.getByRole('button', { name: '知识库管理' })
    await parent.press('Enter')
    const link = nav.getByRole('link', { name: '采集任务' })
    await expect(link).toBeInViewport({ ratio: 1 })
    if (width === 800 || width === 320)
      await page.screenshot({ path: info.outputPath('nav-' + width + '.png') })
    await link.press('Escape')
    await expect(parent).toBeFocused()
    await expect(link).toBeHidden()
    await parent.click()
    await link.click()
    await expect(page).toHaveURL('/knowledge/tasks')
    await expect(link).toBeHidden()
    await nav.getByRole('button', { name: '模型中心' }).click()
    await nav.getByRole('link', { name: '模型评估' }).click()
    await expect(page).toHaveURL('/models/evaluation')
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width)
  }
})
const bookmarks = ['/knowledge/documents', '/knowledge/retrieval']
for (const path of bookmarks) {
  test('旧书签 ' + path + ' 转入医疗资料库，刷新保持新入口', async ({ page, api }) => {
    api.signedIn = true
    await page.goto(path)
    await expect(page).toHaveURL('/knowledge/bases')
    await expect(page).toHaveTitle('医疗资料库 · PatientReplica')
    await page.reload()
    await expect(page.getByRole('heading', { name: '医疗资料库' })).toBeVisible()
    await expect(page.getByRole('link', { name: '医疗资料库' })).toHaveAttribute(
      'aria-current',
      'page',
    )
    await expect(page.getByText('敬请期待', { exact: true })).toBeVisible()
  })
}

test('匿名用户看不到业务分组，访问占位页需登录', async ({ page }) => {
  await page.goto('/health')
  const nav = page.getByRole('navigation', { name: '主导航' })
  await expect(nav.getByRole('button')).toHaveCount(0)
  for (const path of [
    ...targets.map((item) => item[2]),
    ...bookmarks,
    '/knowledge/sources',
    '/knowledge/literature',
  ]) {
    await page.goto(path)
    await expect(page).toHaveURL('/login')
    await expect(page.getByText('敬请期待')).toHaveCount(0)
  }
})

test('桌面菜单搜索按分组和名称匹配，快捷键展开，回车导航并清空', async ({ page, api }, info) => {
  api.signedIn = true
  await page.goto('/operation-logs')
  const nav = page.getByRole('navigation', { name: '主导航' })
  const field = nav.getByRole('searchbox', { name: '搜索菜单' })
  await expect(nav.getByRole('link', { name: '操作日志' })).toHaveAttribute('aria-current', 'page')
  await expect(page.getByText('暂无操作日志')).toBeVisible()
  await page.screenshot({ path: info.outputPath('system-menu.png') })
  await page.getByRole('button', { name: '收起侧栏' }).click()
  await expect(field).toBeHidden()
  await page.keyboard.press('Control+k')
  await expect(field).toBeFocused()
  await field.fill('系统管理')
  await expect(nav.getByRole('link')).toHaveText(['操作日志', '管理员管理', '部门管理', '角色管理'])
  await field.fill('数据清洗')
  await expect(nav.getByRole('button', { name: '数据清洗' })).toBeDisabled()
  await field.press('Enter')
  await expect(page).toHaveURL('/operation-logs')
  await field.fill('找不到')
  await expect(nav.getByRole('status')).toHaveText('未找到匹配的菜单')
  await field.press('Escape')
  await expect(field).toHaveValue('')
  await expect(nav.getByRole('link', { name: '操作日志' })).toBeVisible()
  await field.fill('  系统状态  ')
  await field.press('Enter')
  await expect(page).toHaveURL('/health')
  await expect(field).toHaveValue('')
  await field.fill('模型训练')
  await field.press('Enter')
  await expect(page).toHaveURL('/models/training')
  await expect(nav.getByRole('link', { name: '模型训练' })).toHaveAttribute('aria-current', 'page')
  await page.getByRole('button', { name: '切换到暗色主题' }).click()
  await page.setViewportSize({ width: 1100, height: 420 })
  await expect(page.getByRole('button', { name: '收起侧栏' })).toBeInViewport({ ratio: 1 })
  await nav.getByRole('link', { name: '系统状态' }).scrollIntoViewIfNeeded()
  await expect(nav.getByRole('link', { name: '系统状态' })).toBeInViewport()
  await page.setViewportSize({ width: 800, height: 720 })
  await expect(field).toBeHidden()
})
