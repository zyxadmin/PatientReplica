import { expect, test, loginImage, current, login, png, checkStorage } from './auth-api'

test('匿名根路由、验证码换图、登录请求和身份恢复', async ({ page, api }) => {
  await page.goto('/')
  await expect(page).toHaveURL(/\/login$/)
  await expect(page.getByRole('heading', { name: '欢迎登录' })).toBeVisible()
  await expect(page.getByRole('navigation')).toHaveCount(0)
  const submit = page.getByRole('button', { name: '立即登录' })
  const image = page.locator('form img')
  await expect(image).toHaveAttribute('src', 'data:image/png;base64,' + png)
  const old = api.lastImage
  await submit.click()
  expect(api.count(login)).toBe(0)
  for (const message of ['请输入用户名', '请输入密码', '请输入图形验证码']) {
    await expect(page.getByText(message, { exact: true })).toBeVisible()
  }
  const account = page.getByLabel('用户名', { exact: true })
  const password = page.getByLabel('密码', { exact: true })
  const code = page.getByLabel('图形验证码', { exact: true })
  await account.fill('preview')
  await password.fill('sample-only')
  await expect(password).toHaveAttribute('type', 'password')
  await page.getByRole('button', { name: '显示密码' }).click()
  await expect(password).toHaveAttribute('type', 'text')
  await page.getByRole('button', { name: '隐藏密码' }).press('Enter')
  await expect(password).toHaveAttribute('type', 'password')
  await code.fill('K7M3P')
  await page.getByRole('button', { name: '刷新图形验证码' }).click()
  await expect(code).toBeEmpty()
  await expect(code).toBeFocused()
  await expect.poll(() => api.count(loginImage)).toBe(2)
  const refreshed = api.lastImage
  expect(refreshed).not.toBe(old)
  api.failOnce(login, 401, 'AUTH_INVALID_CREDENTIALS')
  await code.fill('K7M3P')
  await code.press('Enter')
  await expect(page.getByText(/用户名或密码错误/)).toBeVisible()
  expect(api.body(login)).toEqual({
    username: 'preview',
    password: 'sample-only',
    captcha_code: 'K7M3P',
    captcha_id: refreshed,
  })
  await expect.poll(() => api.count(loginImage)).toBe(3)
  await expect(code).toBeEmpty()
  await expect(page).toHaveURL(/\/login$/)
  const id = api.lastImage
  await password.fill(' hello1 X ')
  await code.fill('T9Q2B')
  await submit.click()
  await expect(page).toHaveURL(/\/operation-logs$/)
  expect(api.body(login)).toEqual({
    username: 'preview',
    password: ' hello1 X ',
    captcha_code: 'T9Q2B',
    captcha_id: id,
  })
  await checkStorage(page, api.identity.csrf_token, ' hello1 X ', 'T9Q2B')
  const user = page.getByRole('button', { name: '方宁，用户菜单' })
  await expect(user).toBeVisible()
  api.identity.real_name = '顾嘉'
  const before = api.count(current)
  await page.reload()
  await expect(page.getByRole('button', { name: '顾嘉，用户菜单' })).toBeVisible()
  expect(api.count(current)).toBe(before + 1)
  await page.goto('/login')
  await expect(page).toHaveURL(/\/operation-logs$/)
  expect(api.count(loginImage)).toBe(3)
})

test('宽屏展示病程示意图，紧凑屏幕保留完整表单', async ({ page }) => {
  await page.goto('/login')
  for (const width of [1440, 1024, 800, 390, 320]) {
    await page.setViewportSize({ width, height: 800 })
    await expect(page.getByRole('heading', { name: '患者病程推演平台' })).toBeVisible({
      visible: width >= 992,
    })
    await expect(page.getByRole('button', { name: '刷新图形验证码' })).toBeInViewport({ ratio: 1 })
    await expect(page.getByRole('button', { name: '立即登录' })).toBeInViewport({ ratio: 1 })
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width)
  }
})

test('登录后权限立即失效，重新登录时使用新验证码', async ({ page, api }) => {
  api.failOnce('GET /api/v1/admin-users/me/permissions', 401, 'AUTH_UNAUTHORIZED')
  await page.goto('/login')
  const password = page.getByLabel('密码', { exact: true })
  const code = page.getByLabel('图形验证码', { exact: true })
  const submit = page.getByRole('button', { name: '立即登录' })
  await page.getByLabel('用户名', { exact: true }).fill('fang_ning')
  await expect(page.locator('form img')).toHaveAttribute('src', /^data:image/)
  const consumed = api.lastImage
  await password.fill('sample-only')
  await code.fill('ABCD1')
  await submit.click()
  await page.getByRole('alertdialog').getByRole('button', { name: '重新登录' }).click()
  await expect(code).toBeEmpty()
  await expect(password).toBeEmpty()
  await expect.poll(() => api.count(loginImage)).toBe(2)
  await expect(page.locator('form img')).toHaveAttribute('src', /^data:image/)
  const fresh = api.lastImage
  expect(fresh).not.toBe(consumed)
  await password.fill('sample-only')
  await code.fill('K7M3P')
  await submit.click()
  await expect(page).toHaveURL('/operation-logs')
  expect(api.count(login)).toBe(2)
  expect(api.body(login)).toMatchObject({ captcha_id: fresh, captcha_code: 'K7M3P' })
})
