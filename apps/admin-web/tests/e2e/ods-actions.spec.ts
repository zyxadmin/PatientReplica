import type { Page, Route, Request } from '@playwright/test'
import type { Schema } from '../../src/api/ods/validate'
import { exampleId, mockRead } from '../../src/api/ods/sample'
import { failure } from './auth-api'
import { test, expect, prefix, success } from './ods-api'
// 只在旧处置用例所属的 Playwright 页面内放开能力，所有 API 仍由虚构路由拦截。
test.beforeEach(async ({ page }) => {
  await page.route('**/src/api/ods/availability.ts*', (r) =>
    r.fulfill({
      contentType: 'application/javascript',
      body: 'export const actionsEnabled = true',
    }),
  )
})
const filePath = prefix + '/files/31',
  batchPath = prefix + '/import-batches/' + exampleId
const fileURL = '/ods?batch=' + exampleId + '&file=31',
  batchURL = '/ods?batch=' + exampleId
const time = '2026-12-18T04:00:00Z'
async function checkBatch(page: Page, voided: boolean) {
  const header = page.locator('main header:visible')
  await expect(header.getByText(voided ? '全部作废' : '部分成功', { exact: true })).toBeVisible()
  if (!voided) await expect(header).not.toContainText('全部作废')
  for (const [file, state] of [
    ['随访记录_12.xlsx', '部分成功'],
    ['就诊档案_12.xls', '成功'],
  ] as const) {
    const row = page.getByRole('row').filter({ hasText: file })
    await expect(row).toBeVisible()
    if (voided) await expect(row).toContainText('已作废')
    else {
      await expect(row.getByText(state, { exact: true })).toBeVisible()
      await expect(row).not.toContainText('已作废')
    }
  }
}
const task: Schema['ImportTask'] = {
  id: '91',
  file_id: '31',
  task_type: 1,
  status: 0,
  parent_task_id: '61',
  processed_rows: 0,
  success_rows: 0,
  failed_rows: 0,
  scan_complete: false,
  created_at: time,
  started_at: null,
  finished_at: null,
  current_sheet_name: null,
  total_rows: null,
  progress_percent: null,
  retry_count: 0,
}
async function intercept(page: Page, path: string, handle: (r: Route) => Promise<void>) {
  const writes: Request[] = []
  await page.route('**' + path, async (r) => {
    const req = r.request()
    expect(req.url()).toBe('http://127.0.0.1:5178' + path)
    expect(req.method()).toBe('POST')
    expect(req.headers()['x-csrf-token']).toBe('test-only-token-1')
    writes.push(req)
    await handle(r)
  })
  return writes
}
function button(page: Page, name: string) {
  return page.getByRole('button', { name, exact: true })
}
for (const [action, path, type] of [
  ['重试失败行', 'retry-failed-rows', 1],
  ['整文件重扫', 'rescan', 2],
] as const) {
  test(action + ' 取消不提交，确认后按新任务查询，不把受理提示为成功完成', async ({ page }) => {
    const next = { ...task, task_type: type }
    const writes = await intercept(page, filePath + '/' + path, (r) => success(r, next, 202))
    let queried = false
    await page.route('**/api/v1/ods/import-tasks/91', async (r) => {
      expect(r.request().method()).toBe('GET')
      queried = true
      await success(r, next)
    })
    await page.goto(fileURL)
    await expect(button(page, '重试失败行')).toBeVisible()
    await button(page, action).click()
    const dialog = page.getByRole('dialog')
    await expect(dialog).toContainText('随访记录_12.xlsx')
    await dialog.getByRole('button', { name: '取消' }).click()
    await expect(dialog).toBeHidden()
    expect(writes).toHaveLength(0)
    await button(page, action).click()
    await dialog.getByRole('button', { name: /确认/ }).click()
    await expect.poll(() => queried).toBe(true)
    expect(writes).toHaveLength(1)
    expect(writes[0]!.postData()).toBeNull()
    await expect(
      page
        .getByRole('dialog')
        .getByText(/等待中/)
        .first(),
    ).toBeVisible()
    await expect(page.getByText(/导入成功|重试成功|重扫成功/)).toHaveCount(0)
  })
}
for (const [name, url, path] of [
  ['作废文件', fileURL, filePath],
  ['整批作废', batchURL, batchPath],
] as const) {
  test(name + ' 必填原因、对象、确认与作废后历史', async ({ page }) => {
    const reason = '虚构样例已由新版替代'
    const data = mockRead(new URL(path, 'http://127.0.0.1:5178'))
    if (!('file_hash' in data || 'batch_no' in data)) throw Error('详情样例缺失')
    const result =
      'file_hash' in data
        ? ({
            ...data,
            voided_at: time,
            voided_by: '模拟管理员',
            void_reason: reason,
          } satisfies Schema['FileDetail'])
        : ({
            ...data,
            status: 6,
            file_count: 0,
            success_rows: 0,
            total_rows: 0,
            failed_rows: 0,
          } satisfies Schema['BatchDetail'])
    const writes = await intercept(page, path + '/void', async (r) => {
      await page.route('**' + path, (r) => success(r, result))
      if (name === '整批作废') {
        const list = mockRead(new URL(batchPath + '/files', 'http://127.0.0.1:5178'))
        if (!('items' in list)) throw Error('列表样例缺失')
        await page.route('**' + batchPath + '/files?*', (r) =>
          success(r, { ...list, items: list.items.map((f) => ({ ...f, voided_at: time })) }),
        )
      }
      await success(r, result)
    })
    await page.goto(url)
    await expect(button(page, name)).toBeVisible()
    if (name === '整批作废') await checkBatch(page, false)
    await button(page, name).click()
    const dialog = page.getByRole('dialog')
    await expect(dialog).toContainText(name === '作废文件' ? '随访记录_12.xlsx' : '十二月随访汇总')
    await expect(dialog).toContainText(/统计/)
    const input = dialog.getByLabel('作废原因')
    const confirm = dialog.getByRole('button', { name: /确认/ })
    await input.fill('   ')
    await expect(confirm).toBeDisabled()
    expect(writes).toHaveLength(0)
    await input.fill(reason)
    await confirm.click()
    await expect(dialog).toBeHidden()
    await expect(button(page, name)).toBeDisabled()
    expect(writes).toHaveLength(1)
    expect(writes[0]!.postDataJSON()).toEqual({ void_reason: reason })
    if (name === '作废文件') {
      await expect(page.getByText(reason, { exact: false })).toBeVisible()
      await expect(button(page, '重试失败行')).toBeDisabled()
      await expect(button(page, '整文件重扫')).toBeDisabled()
      await expect(page.getByText('首次导入', { exact: false })).toBeVisible()
    } else {
      await checkBatch(page, true)
    }
  })
}
test('进行中任务禁止作废和重扫，无失败行时不能重试', async ({ page }) => {
  await page.goto('/ods?batch=22')
  await expect(button(page, '整批作废')).toBeDisabled()
  await button(page, '文件详情').click()
  await expect(button(page, '作废文件')).toBeDisabled()
  await expect(button(page, '整文件重扫')).toBeDisabled()
  await expect(button(page, '重试失败行')).toBeDisabled()
  await page.goto('/ods?batch=23&file=34')
  await expect(button(page, '重试失败行')).toBeDisabled()
  await expect(button(page, '整文件重扫')).toBeEnabled()
})
test('整批作废冲突不局部作废，不展示错误原文', async ({ page }) => {
  const writes = await intercept(page, batchPath + '/void', (r) => failure(r, 409, 'ODS_CONFLICT'))
  await page.goto(batchURL)
  await expect(button(page, '整批作废')).toBeVisible()
  await checkBatch(page, false)
  await button(page, '整批作废').click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('作废原因').fill('模拟原因')
  await dialog.getByRole('button', { name: /确认/ }).click()
  await expect(page.getByRole('alert')).toContainText(/冲突|进行中|状态/)
  await expect(page.getByRole('alert')).not.toContainText('private-server-detail')
  if (await dialog.isVisible()) await dialog.getByRole('button', { name: '取消' }).click()
  await checkBatch(page, false)
  await expect(button(page, '整批作废')).toBeEnabled()
  expect(writes).toHaveLength(1)
})
test('重试超时先核对任务，不自动重发', async ({ page, reads }) => {
  const writes = await intercept(page, filePath + '/retry-failed-rows', (r) => r.abort('timedout'))
  await page.goto(fileURL)
  await expect(button(page, '重试失败行')).toBeVisible()
  await expect(page.getByText('首次导入', { exact: false })).toBeVisible()
  const histories = () => reads.filter((r) => r.pathname === filePath + '/tasks').length
  const before = histories()
  await button(page, '重试失败行').click()
  await page.getByRole('dialog').getByRole('button', { name: /确认/ }).click()
  await expect(page.getByRole('alert')).toContainText(/核实|核对/)
  await expect.poll(histories).toBeGreaterThan(before)
  expect(writes).toHaveLength(1)
})
test('等待中与进行中都不能作废，前端不放行重叠任务', async ({ page }) => {
  const file = mockRead(new URL(filePath, 'http://127.0.0.1:5178'))
  const batch = mockRead(new URL(batchPath, 'http://127.0.0.1:5178'))
  if (!('file_hash' in file) || !('batch_no' in batch)) throw Error('缺少详情')
  await page.route('**' + filePath, (r) =>
    success(r, { ...file, status: 0 } satisfies Schema['FileDetail']),
  )
  await page.route('**' + batchPath, (r) =>
    success(r, { ...batch, status: 0 } satisfies Schema['BatchDetail']),
  )
  await page.goto(batchURL)
  await expect(button(page, '整批作废')).toBeDisabled()
  await page.goto(fileURL)
  for (const name of ['作废文件', '重试失败行', '整文件重扫'])
    await expect(button(page, name)).toBeDisabled()
})
test('受理后进度查询失败只重查新任务，不重发写请求', async ({ page }) => {
  const writes = await intercept(page, filePath + '/retry-failed-rows', (r) =>
    success(r, task, 202),
  )
  let attempts = 0
  await page.route('**/api/v1/ods/import-tasks/91', (r) =>
    ++attempts === 1 ? failure(r, 503, 'ODS_NOT_READY') : success(r, task),
  )
  await page.goto(fileURL)
  await expect(button(page, '重试失败行')).toBeVisible()
  await button(page, '重试失败行').click()
  await page.getByRole('dialog').getByRole('button', { name: /确认/ }).click()
  const alert = page.getByRole('alert')
  await expect(alert).toContainText('未就绪')
  await alert.getByRole('button', { name: /重试|重新查询/ }).click()
  await expect(
    page
      .getByRole('dialog')
      .getByText(/等待中/)
      .first(),
  ).toBeVisible()
  expect(attempts).toBe(2)
  expect(writes).toHaveLength(1)
})
