import { expect, type Page } from '@playwright/test'

export async function openCreate(page: Page) {
  await page.route('http://127.0.0.1:5178/api/v1/admin-users?*', async (route) => {
    expect(route.request().method()).toBe('GET')
    expect(route.request().headers()['x-csrf-token']).toBeUndefined()
    expect(route.request().headers().authorization).toBeUndefined()
    await route.fulfill({
      json: {
        code: 'SUCCESS',
        message: 'ok',
        request_id: 'list_1',
        data: { items: [], total: 0, page: 1, page_size: 10 },
      },
    })
  })
  await page.getByRole('button', { name: '系统管理' }).click()
  await page.getByRole('link', { name: '管理员管理' }).click()
  const create = page.getByRole('button', { name: '新增账号' })
  await create.click()
  return create
}
