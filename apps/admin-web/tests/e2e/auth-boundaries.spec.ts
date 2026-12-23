import {
  expect,
  test,
  change,
  create,
  signupImage,
  loginImage,
  login,
  current,
  logout,
  failure,
  type AuthApi,
} from './auth-api'
import type { Page } from '@playwright/test'
import { openCreate } from './open-create'

async function open(page: Page, api: AuthApi, label: string) {
  api.signedIn = true
  await page.goto('/health')
  await page.getByRole('button', { name: '方宁，用户菜单' }).click()
  await page.getByRole('menuitem', { name: label }).click()
}
async function openSignup(page: Page, api: AuthApi) {
  api.signedIn = true
  await page.goto('/health')
  await openCreate(page)
}
async function signup(page: Page, api: AuthApi) {
  await openSignup(page, api)
  await page.getByPlaceholder('请输入用户名').fill('chenyu')
  await page.getByPlaceholder('请输入姓名').fill('陈雨')
  await page.getByPlaceholder('请输入 11 位手机号').fill('13900000000')
  await page.getByPlaceholder('请输入邮箱').fill('example@example.org')
  await page.getByPlaceholder('请输入验证码').fill('A2BCD')
}
test('匿名可查系统状态，预览入口和匿名开户不可用', async ({ page, api }) => {
  await page.goto('/health')
  await expect(page.getByText('数据库已就绪')).toBeVisible()
  await expect(page.getByRole('button', { name: '登录', exact: true })).toBeVisible()
  await page.goto('/account-preview')
  await expect(page.getByRole('heading', { name: '页面不存在' })).toBeVisible()
  await expect(page.getByText('林晓')).toHaveCount(0)
  expect(api.count(signupImage)).toBe(0)
})
test('认证服务故障时仍可查看公开健康状态', async ({ page, api }) => {
  api.failOnce(current, 503, 'AUTH_DEPENDENCY_UNAVAILABLE')
  await page.goto('/health')
  await expect(page.getByText('数据库已就绪')).toBeVisible()
  await expect(page.getByText(/暂不可用|暂时不可用|身份查询失败/)).toBeVisible()
  expect(api.count(current)).toBe(1)
})
test('到期时间取自身份响应，固定到期后必须重登', async ({ page, api }) => {
  await page.clock.install()
  const now = Date.parse('2026-12-17T08:12:00Z')
  await page.clock.setFixedTime(now)
  api.identity.expires_at = new Date(now + 60_000).toISOString()
  api.signedIn = true
  await page.goto('/health')
  await page.getByRole('button', { name: '方宁，用户菜单' }).click()
  const time = await page.evaluate(
    (iso) => new Date(iso).toTimeString().slice(0, 5),
    api.identity.expires_at,
  )
  await expect(page.getByRole('menu')).toContainText(time)
  await page.clock.setFixedTime(now + 61_000)
  api.signedIn = false
  await page.clock.fastForward(61000)
  await expect(page).toHaveURL(/\/login$/)
  await expect(page.getByText(/登录已失效|登录已过期/)).toBeVisible()
  expect(api.count(login)).toBe(0)
})
test('开户验证码请求失效，清理用户菜单及弹窗', async ({ page, api }) => {
  api.reply.set(signupImage, (r) => {
    api.signedIn = false
    return failure(r, 401, 'AUTH_UNAUTHORIZED')
  })
  await openSignup(page, api)
  await expect(page).toHaveURL(/\/login$/)
  await expect(page.getByRole('button', { name: '方宁，用户菜单' })).toHaveCount(0)
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.getByText(/登录已失效|登录已过期/)).toBeVisible()
  expect(api.count(signupImage)).toBe(1)
})
for (const [status, code] of [
  [429, 'COMMON_RATE_LIMITED'],
  [503, 'AUTH_DEPENDENCY_UNAVAILABLE'],
] as const) {
  test('取图失败不能提交 ' + status, async ({ page, api }) => {
    api.failOnce(loginImage, status, code)
    await page.goto('/login')
    await expect(
      page.getByText(status === 429 ? /30\s*秒/ : /暂不可用|暂时不可用|加载失败/),
    ).toBeVisible()
    await expect(page.getByRole('button', { name: '立即登录' })).toBeDisabled()
    await expect(page.getByText('private-server-detail')).toHaveCount(0)
    expect(api.count(loginImage)).toBe(1)
    expect(api.count(login)).toBe(0)
  })
}
for (const [field, label] of [
  ['USERNAME', '用户名'],
  ['EMAIL', '邮箱'],
  ['PHONE', '手机号'],
] as const) {
  test(field + ' 冲突保留资料并更换验证码', async ({ page, api }) => {
    api.failOnce(create, 409, field + '_CONFLICT')
    await signup(page, api)
    await page.getByRole('button', { name: '创建账号' }).click()
    await expect(page.getByText(new RegExp(label + '.*已'))).toBeVisible()
    await expect(page.getByPlaceholder('请输入邮箱')).toHaveValue('example@example.org')
    await expect(page.getByPlaceholder('请输入验证码')).toBeEmpty()
    await expect.poll(() => api.count(signupImage)).toBe(2)
    expect(api.count(create)).toBe(1)
    expect(api.body(create)).toMatchObject({ email: 'example@example.org' })
  })
}
for (const operation of [create, change]) {
  test(operation + ' 等待期间不能重复提交，丢失响应不自动重试', async ({ page, api }) => {
    test.setTimeout(45000)
    let release!: () => void
    const wait = new Promise<void>((resolve) => {
      release = resolve
    })
    api.reply.set(operation, async (r) => {
      await wait
      await r.abort('timedout')
    })
    if (operation === create) await signup(page, api)
    else {
      await open(page, api, '修改密码')
      await page.getByPlaceholder('请输入当前密码').fill('oldA1234')
      await page.getByPlaceholder('请输入新密码').fill('newB1234')
      await page.getByPlaceholder('请再次输入新密码').fill('newB1234')
    }
    const submit = page.getByRole('button', {
      name: operation === create ? '创建账号' : '确认修改',
    })
    try {
      await submit.click()
      await expect.poll(() => api.count(operation)).toBe(1)
      await expect(submit).toBeDisabled()
      await page
        .getByRole('dialog')
        .locator('form')
        .evaluate((form) => {
          if (!(form instanceof HTMLFormElement)) throw new Error('缺少提交表单')
          form.requestSubmit()
        })
    } finally {
      release()
    }
    await expect(page.getByText(/结果.*(确认|未知|确定)|无法确认/)).toBeVisible()
    // 观察真实计时器与网络事件，覆盖失败处理时已经安排的延迟重试。
    await page.waitForTimeout(15000)
    expect(api.count(operation)).toBe(1)
  })
}
test('退出失败不伪造成功', async ({ page, api }) => {
  api.failOnce(logout, 403, 'AUTH_FORBIDDEN')
  await open(page, api, '退出登录')
  await page.getByRole('dialog').getByRole('button', { name: '退出登录' }).click()
  await expect(page.getByText(/退出失败|请求校验失败|退出登录失败/)).toBeVisible()
  await expect(page).toHaveURL(/\/health$/)
  expect(api.count(logout)).toBe(1)
})

test('开户写冲突先刷新核对，禁止自动重发与复用已消费的验证码', async ({ page, api }) => {
  api.failOnce(create, 409, 'WRITE_CONFLICT')
  await signup(page, api)
  const d = page.getByRole('dialog')
  const submit = d.getByRole('button', { name: '创建账号' })
  await submit.click()
  await expect(d.getByRole('alert')).toContainText(/并发.*刷新.*用户名.*核实/)
  await expect(submit).toBeDisabled()
  await expect(d.getByPlaceholder('请输入验证码')).toBeEmpty()
  await d.locator('form').evaluate((form) => {
    if (!(form instanceof HTMLFormElement)) throw new Error('缺少开户表单')
    form.requestSubmit()
  })
  await page.waitForLoadState('networkidle')
  expect(api.count(create)).toBe(1)
  expect(api.count(signupImage)).toBe(1)
  await d.getByRole('button', { name: '取消' }).click()
  await expect(d).toHaveCount(0)
  await expect(page.getByRole('button', { name: '新增账号' })).toBeEnabled()
})
