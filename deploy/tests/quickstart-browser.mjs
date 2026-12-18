// Isolated test only. Read the disposable credential from stdin, never from argv.
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { resolve } from 'node:path'

const { chromium, expect } = createRequire(resolve('package.json'))('@playwright/test')
const password = readFileSync(0, 'utf8')
async function checkedResponse(response) {
  const body = await response.json()
  const headers = await response.allHeaders()
  if (JSON.stringify([headers, body]).includes(JSON.stringify(password).slice(1, -1))) {
    throw new Error('initial credential disclosed by the web response')
  }
  return body
}
const browser = await chromium.launch({ channel: process.env.PW_CHANNEL || 'msedge' })
try {
  const page = await browser.newPage({ baseURL: process.argv[2] })
  await page.goto('/login')
  await expect(page.getByAltText('登录验证码')).toBeVisible()
  await page.getByLabel('用户名', { exact: true }).fill('zyx_admin')
  await page.getByLabel('密码', { exact: true }).fill(password)
  await page.getByLabel('图形验证码', { exact: true }).fill('A2BCD')
  const session = page.waitForResponse(r =>
    r.url() === process.argv[2] + '/api/v1/sessions' && r.request().method() === 'POST')
  await page.getByRole('button', { name: '立即登录' }).click()
  const login = await session
  expect(login.status()).toBe(200)
  const body = await checkedResponse(login)
  expect(body.data.username).toBe('zyx_admin')
  expect(body.request_id).toMatch(/^[a-f0-9]{32}$/)
  await page.waitForURL('**/operation-logs')
  const current = page.waitForResponse(r => r.url().endsWith('/api/v1/sessions/current'))
  await page.reload()
  expect((await checkedResponse(await current)).data.id).toBe(body.data.id)
  await expect(page.getByRole('heading', { name: '操作日志' })).toBeVisible()
  await expect(async () => {
    await page.reload()
    const logs = page.getByRole('region', { name: '操作日志列表', exact: true })
    await expect(logs.locator('table tbody')).toContainText('登录', { timeout: 3000 })
  }).toPass({ timeout: 30000 })
  process.stdout.write(JSON.stringify({ id: body.data.id, request: body.request_id }))
} finally {
  await browser.close()
}
