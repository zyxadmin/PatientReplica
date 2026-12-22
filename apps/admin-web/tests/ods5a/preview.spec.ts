import { test, expect } from '../e2e/auth-api'
import { button, confirm, open, first, exampleId } from './cases'
import { institutions } from '../../src/api/ods/sample'

test.beforeEach(async ({ api, page }) => {
  api.signedIn = true
  await page.route('**/api/v1/ods/**', async (route) => {
    await route.abort()
    throw Error('开发预览不应访问真实 ODS')
  })
})
test('显式开发预览单独作废后整批处置，保留先前原因，刷新重置', async ({ page }) => {
  await open(page, 'file')
  await expect(page.locator('main')).toContainText('开发预览')
  await (await confirm(page, 'file', '预览用例甲')).click()
  await expect(page.locator('main header:visible')).toContainText('已作废')
  await expect(button(page, '重新导入')).toBeDisabled()
  await button(page, '返回批次详情').click()
  await expect(page.locator('main')).toContainText(/有效文件\s*1 份/)
  await (await confirm(page, 'batch', '预览用例乙')).click()
  await expect(page.locator('main header:visible')).toContainText('全部作废')
  const rows = page.getByLabel('批次文件列表', { exact: true }).locator('tbody tr')
  await expect(rows.filter({ hasText: '已作废' })).toHaveCount(2)
  await rows.filter({ hasText: first.file_name }).getByRole('button', { name: '文件详情' }).click()
  await expect(page.locator('main')).toContainText('预览用例甲')
  await expect(page.locator('main')).not.toContainText('预览用例乙')
  await page.reload()
  await expect(button(page, '作废文件')).toBeEnabled()
  await expect(page.locator('main')).not.toContainText('预览用例甲')
})
test('虚构上传、作废、同内容重新上传得到新批次', async ({ page }) => {
  async function upload() {
    await button(page, '新建导入批次').click()
    const dialog = page.getByRole('dialog')
    await dialog.getByRole('combobox', { name: '医疗机构' }).click()
    await page.getByRole('option', { name: institutions[0]!.institution_name }).click()
    await dialog.locator('input[type=file]').setInputFiles({
      name: 'synthetic.xlsx',
      mimeType: 'application/octet-stream',
      buffer: Buffer.from([1, 2, 3]),
    })
    await button(page, '提交导入').click()
    await expect(dialog).toContainText('已受理')
    await button(page, '查看批次').click()
    await expect(page.getByLabel('批次文件列表', { exact: true })).toContainText('synthetic.xlsx')
    return new URL(page.url()).searchParams.get('batch')
  }
  await page.goto('/ods')
  const before = await upload()
  expect(before).toBeTruthy()
  expect(before).not.toBe(exampleId)
  await button(page, '文件详情').click()
  await (await confirm(page, 'file')).click()
  await expect(page.locator('main header:visible')).toContainText('已作废')
  await button(page, '返回批次详情').click()
  await expect(page.locator('main header:visible')).toContainText('全部作废')
  await button(page, '返回导入批次').click()
  const after = await upload()
  expect(after).toBeTruthy()
  expect(after).not.toBe(before)
})
