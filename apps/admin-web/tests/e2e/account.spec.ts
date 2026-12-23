import {
  expect,
  test,
  signupImage,
  create,
  change,
  logout,
  initial,
  checkStorage,
  png,
} from './auth-api'
import { openCreate } from './open-create'
test.beforeEach(async ({ page, api }) => {
  api.signedIn = true
  await page.goto('/health')
})

test('账户菜单沿用随机头像，管理员管理页的新增账号在屏幕中央打开', async ({ page }) => {
  const user = page.getByRole('button', { name: '方宁，用户菜单' })
  const avatar = user.locator('img')
  await expect(user).toBeVisible()
  await expect(avatar).toHaveAttribute(
    'src',
    /^\/src\/assets\/avatars\/(penguin|red-panda|sea-otter|snowy-owl)\.png$/,
  )
  const src = await avatar.getAttribute('src')
  await page.reload()
  await expect(user).toBeVisible()
  await expect(avatar).toHaveAttribute('src', src ?? '')
  await expect
    .poll(() => avatar.evaluate((el) => el instanceof HTMLImageElement && el.naturalWidth > 0))
    .toBe(true)
  await openCreate(page)
  const dialog = page.getByRole('dialog', { name: '新增账号' })
  for (const [width, height] of [
    [1280, 720],
    [360, 640],
  ] as const) {
    await page.setViewportSize({ width, height })
    await expect(dialog).toBeVisible()
    await expect
      .poll(async () =>
        dialog.evaluate((el) => {
          const r = el.getBoundingClientRect()
          return Math.max(
            Math.abs(r.left + r.right - innerWidth),
            Math.abs(r.top + r.bottom - innerHeight),
          )
        }),
      )
      .toBeLessThan(4)
    await expect(page.getByRole('button', { name: '创建账号' })).toBeInViewport({ ratio: 1 })
  }
})

test('管理员管理页开户后保持身份且只展示一次服务端密码', async ({ page, api }) => {
  api.identity.csrf_token = 'test-refreshed-token'
  await page.reload()
  const createItem = await openCreate(page)
  const submit = page.getByRole('button', { name: '创建账号' })
  await submit.click()
  await expect(page.getByText('请输入姓名', { exact: true })).toBeVisible()
  await page.getByPlaceholder('请输入用户名').fill('chenyu')
  await page.getByPlaceholder('请输入姓名').fill('陈雨')
  await page.getByPlaceholder('请输入 11 位手机号').fill('13900000000')
  const code = page.getByPlaceholder('请输入验证码')
  await expect(page.getByRole('dialog').locator('img')).toHaveAttribute(
    'src',
    'data:image/png;base64,' + png,
  )
  expect(api.count(create)).toBe(0)
  api.failOnce(create, 400, 'CAPTCHA_INVALID')
  await code.fill('ZZZZZ')
  await submit.click()
  await expect(page.getByText('验证码有误', { exact: false })).toBeVisible()
  await page.getByRole('button', { name: '刷新开户验证码' }).click()
  await expect.poll(() => api.count(signupImage)).toBe(3)
  await code.fill('R5T7K')
  const id = api.lastImage
  await submit.click()
  const result = page.getByRole('dialog')
  await expect(result.locator('code').first()).toHaveText('chenyu')
  await expect(result.locator('code').last()).toHaveText(initial)
  expect(api.body(create)).toEqual({
    username: 'chenyu',
    real_name: '陈雨',
    phone: '13900000000',
    captcha_code: 'R5T7K',
    captcha_id: id,
    is_admin: false,
  })
  await checkStorage(page, initial, api.identity.csrf_token, '13900000000')
  // 隔离系统剪贴板，检查两个复制按钮各自传入的值。
  const copied: string[] = []
  await page.exposeFunction('captureExample', (value: string) => copied.push(value))
  await page.evaluate(() => {
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText: Reflect.get(window, 'captureExample') },
    })
  })
  for (const label of ['用户名', '初始密码']) {
    await result.getByRole('button', { name: '复制' + label }).click()
    await expect(result.getByRole('status')).toHaveText(label + '已复制')
  }
  expect(copied).toEqual(await result.locator('code').allTextContents())
  await page.keyboard.press('Escape')
  await expect(result).toBeVisible()
  await page.getByRole('button', { name: '已保存，关闭' }).click()
  await expect(result).toHaveCount(0)
  await expect(createItem).toBeFocused()
  await expect(page.getByRole('button', { name: '方宁，用户菜单' })).toBeVisible()
  await createItem.click()
  await expect(page.getByPlaceholder('请输入用户名')).toBeEmpty()
  await expect(page.getByText(initial)).toHaveCount(0)
  expect(api.count(create)).toBe(2)
})

test('小屏改密检查强度和重复输入，成功后返回登录页', async ({ page, api }) => {
  await page.setViewportSize({ width: 360, height: 640 })
  await page.getByRole('button', { name: '方宁，用户菜单' }).click()
  await page.getByRole('menuitem', { name: '修改密码' }).click()
  await page.getByPlaceholder('请输入当前密码').fill('sample')
  await page.getByPlaceholder('请输入新密码').fill('short')
  const save = page.getByRole('button', { name: '确认修改' })
  await save.click()
  await expect(page.getByText(/且需包含/)).toBeVisible()
  await page.getByPlaceholder('请输入新密码').fill('DemoPass9')
  await save.click()
  await expect(page.getByText('两次输入的新密码不一致')).toBeVisible()
  expect(api.count(change)).toBe(0)
  await page.getByPlaceholder('请再次输入新密码').fill('DemoPass9')
  api.failOnce(change, 403, 'CURRENT_PASSWORD_INVALID')
  await save.click()
  await expect(page.getByText(/当前密码错误|当前密码不正确/)).toBeVisible()
  await expect(page).toHaveURL(/\/health$/)
  await page.getByPlaceholder('请输入当前密码').fill('oldPass1')
  await save.click()
  await expect(page).toHaveURL(/\/login$/)
  expect(api.count(change)).toBe(2)
  expect(api.body(change)).toEqual({ current_password: 'oldPass1', new_password: 'DemoPass9' })
  await checkStorage(page, 'DemoPass9', 'oldPass1', api.identity.csrf_token)
})

test('退出可取消，确认后返回登录页', async ({ page, api }) => {
  for (const name of ['取消', '退出登录']) {
    await page.getByRole('button', { name: '方宁，用户菜单' }).click()
    await page.getByRole('menuitem', { name: '退出登录' }).click()
    await page.getByRole('dialog').getByRole('button', { name, exact: true }).click()
    await expect(page.getByRole('dialog')).toHaveCount(0)
    expect(api.count(logout)).toBe(name === '取消' ? 0 : 1)
  }
  await expect(page).toHaveURL(/\/login$/)
  expect(
    await page.evaluate(() => sessionStorage.getItem('patient-replica.admin.demo-avatar')),
  ).toBeNull()
})
