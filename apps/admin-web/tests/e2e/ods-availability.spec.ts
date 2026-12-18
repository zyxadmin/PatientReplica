import { test, expect, prefix } from './ods-api'
import { exampleId } from '../../src/api/ods/sample'

test('I8 保留历史 XLS 列表、详情与浏览，停用整批作废和文件处置', async ({ page, reads }) => {
  const writes: string[] = []
  await page.route('**/api/v1/ods/**', async (r) => {
    if (r.request().method() === 'GET') return r.fallback()
    writes.push(r.request().method())
    await r.abort()
  })
  const button = (name: string) => page.getByRole('button', { name, exact: true })
  await page.goto('/ods?batch=' + exampleId)
  const old = page.getByRole('row').filter({ hasText: '就诊档案_12.xls' })
  await expect(old).toBeVisible()
  await expect.soft(button('整批作废')).toBeDisabled()
  await old.getByRole('button', { name: '文件详情' }).click()
  await expect(page.getByRole('heading', { name: '就诊档案_12.xls', exact: true })).toBeVisible()
  expect(reads.some((q) => q.pathname === prefix + '/files/32')).toBe(true)
  await button('原始数据').click()
  await button('浏览').first().click()
  await expect(page.getByLabel('原始记录', { exact: true })).toBeVisible()
  await page.goto('/ods?batch=' + exampleId + '&file=31')
  await expect(page.getByRole('heading', { name: '随访记录_12.xlsx' })).toBeVisible()
  for (const name of ['重试失败行', '整文件重扫', '作废文件'])
    await expect.soft(button(name)).toBeDisabled()
  await expect.soft(page.locator('main')).toContainText(/暂缓|暂未开放/)
  await button('查看进度').first().click()
  await expect(page.getByRole('dialog')).toContainText('首次导入')
  expect(writes).toEqual([])
})
