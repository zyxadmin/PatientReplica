import { join } from 'node:path'
import type { Page } from '@playwright/test'
import { test, expect, institution } from '../e2e/ods-api'
import { button, scenario, openFile, history, filePath } from '../e2e/ods-fourth'
import { batchURL, filesPath, first, uploadPath } from '../ods5a/cases'

// The browser never connects to a live listener. The existing page routes own the API.
// Serve only the assets extracted from this variant of the actual runtime image.
async function mount(page: Page, variant: string) {
  const run = process.env.ODS5B_RUN ?? ''
  expect(run).toMatch(/^[A-Za-z0-9_-]+$/)
  const root = join('.cache/ods5b', run, variant)
  await page.context().route('**/*', async (r) => {
    const u = new URL(r.request().url())
    expect(u.origin).toBe('http://127.0.0.1:5178')
    if (u.pathname === '/ods') return r.fulfill({ path: join(root, 'index.html') })
    if (/^\/assets\/[\w.-]+\.(js|css|woff2|svg|png)$/.test(u.pathname))
      return r.fulfill({ path: join(root, u.pathname) })
    return r.abort()
  })
}
for (const variant of [
  'default',
  'retry_failed_rows',
  'rescan',
  'void_file',
  'void_batch',
  'all',
]) {
  test(variant + ' 镜像四项操作独立控制', async ({ page, reads }) => {
    await mount(page, variant)
    const s = await scenario(page)
    async function check(label: string, key: string) {
      const entry = button(page, label)
      await expect(entry).toBeVisible()
      await expect
        .soft(entry, key)
        .toBeEnabled({ enabled: variant === 'all' || variant === key, timeout: 1500 })
    }
    for (const [action, key] of [
      ['RETRY_FAILED_ROWS', 'retry_failed_rows'],
      ['RESCAN', 'rescan'],
    ] as const) {
      s.file.recommended_action = action
      s.reads.length = 0
      await openFile(page)
      await expect(history(page).locator('tbody tr').first()).toBeVisible()
      expect(s.reads.some((u) => u.pathname === filePath)).toBe(true)
      await check('重新导入', key)
      await check('作废文件', 'void_file')
    }
    await page.goto(batchURL)
    await expect(page.getByLabel('批次文件列表', { exact: true })).toContainText(first.file_name)
    expect(reads.some((u) => u.pathname === filesPath)).toBe(true)
    await check('整批作废', 'void_batch')
    expect(s.writes).toHaveLength(0)
  })
}

for (const status of [413, 502, 504, 'timeout'] as const) {
  test('上传遇到 ' + status + ' 保留公开提示且不自动重投', async ({ page }) => {
    await mount(page, 'default')
    let posts = 0
    await page.route('**' + uploadPath, async (r) => {
      if (r.request().method() !== 'POST') return r.fallback()
      posts++
      expect(r.request().headers()['x-csrf-token']).toBe('test-only-token-1')
      expect(r.request().headers()['idempotency-key']).toBeTruthy()
      if (status === 'timeout') return r.abort('timedout')
      return r.fulfill({
        status,
        contentType: 'text/html',
        body: '<html>private-gateway-detail</html>',
      })
    })
    await page.clock.install()
    await page.goto('/ods')
    await button(page, '新建导入批次').click()
    const dialog = page.getByRole('dialog', { name: '新建导入批次' })
    await dialog.getByRole('combobox', { name: '医疗机构' }).click()
    await page.getByRole('option', { name: institution.institution_name }).click()
    await dialog.locator('input[type=file]').setInputFiles({
      name: 'fiction.xlsx',
      mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      buffer: Buffer.from('fiction'),
    })
    await button(page, '提交导入').click()
    await expect(dialog.getByRole('alert')).toContainText(
      status === 413
        ? '文件大小或数量超出限制'
        : '提交结果未知，请先核实批次或任务记录，避免重复提交',
    )
    await expect(page.locator('body')).not.toContainText('private-gateway-detail')
    await page.clock.fastForward(30000)
    await expect(dialog.getByRole('alert')).toBeVisible()
    expect(posts).toBe(1)
  })
}
