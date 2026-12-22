import { test, expect, prefix, success } from './ods-api'
import { exampleId } from '../../src/api/ods/sample'
import {
  activate,
  button,
  confirm,
  detail,
  history,
  openFile,
  scenario,
  original,
  sample,
  batchPath,
} from './ods-fourth'

test('旧响应保留历史 XLS 列表、详情与浏览，停用整批作废和文件处置', async ({ page, reads }) => {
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
  for (const name of ['重新导入', '作废文件']) await expect.soft(button(name)).toBeDisabled()
  for (const name of ['重试失败行', '整文件重扫']) await expect(button(name)).toHaveCount(0)
  await expect.soft(page.locator('main')).toContainText(/暂缓|暂未开放|未提供|暂时无法|暂不支持/)
  await page
    .getByLabel('导入任务列表', { exact: true })
    .getByRole('button', { name: /查看/ })
    .first()
    .click()
  await expect(page.getByRole('dialog')).toContainText('首次导入')
  expect(writes).toEqual([])
})

for (const [reason, message] of [
  ['ACTIVE_TASK', /等待|正在导入|处理中/],
  ['VOIDED', /已作废/],
  ['NO_ACTION', /没有可|无需|无可/],
  ['STRUCTURE_ERROR', /结构|字段字典/],
  ['ORIGINAL_INVALID', /原始文件|原件/],
  ['RESOURCE_LIMIT', /限制|资源/],
  ['CONTENT_CONFLICT', /不一致|冲突/],
  ['NOT_READY', /服务.*(未开放|未就绪|不可用)/],
] as const) {
  test('服务器阻止重新导入 ' + reason, async ({ page }) => {
    const s = await scenario(page)
    s.file = { ...detail, action_block_reason: reason, recommended_action: null }
    if (reason === 'ACTIVE_TASK') activate(s)
    if (reason === 'VOIDED')
      Object.assign(s.file, {
        voided_at: original.finished_at,
        voided_by: '测试员',
        void_reason: '历史样例',
      })
    await openFile(page)
    await expect(history(page)).toContainText('首次导入')
    await expect(button(page, '重新导入')).toBeDisabled()
    await expect(button(page, '作废文件')).toBeDisabled()
    await expect(page.locator('main')).toContainText(message)
    await expect(page.locator('main')).not.toContainText(reason)
    expect(s.writes).toHaveLength(0)
  })
}
for (const [name, change] of [
  ['未知建议', { recommended_action: 'FUTURE_ACTION' }],
  ['空建议', { recommended_action: null }],
  ['缺失前序', { latest_task_id: undefined }],
  ['空前序', { latest_task_id: null }],
  ['自相矛盾', { action_block_reason: 'ACTIVE_TASK' }],
  ['未知阻止原因', { recommended_action: null, action_block_reason: 'PRIVATE_REASON' }],
] as const) {
  test(name + ' 仍能查看文件和历史，操作安全关闭', async ({ page }) => {
    const s = await scenario(page)
    Object.assign(s.file, change)
    await openFile(page)
    await expect(history(page)).toContainText('首次导入')
    await expect(button(page, '重新导入')).toBeDisabled()
    await expect(page.locator('main')).not.toContainText(/FUTURE_ACTION|PRIVATE_REASON/)
    expect(s.writes).toHaveLength(0)
  })
}

test('历史全部作废的批次仍能浏览文件、原因及任务，无作废写入', async ({ page }) => {
  const s = await scenario(page)
  const batch = sample(batchPath)
  if (!('batch_no' in batch)) throw Error('缺少批次')
  const file = {
    ...detail,
    voided_at: original.finished_at,
    voided_by: '测试员',
    void_reason: '历史样例',
    recommended_action: null,
    action_block_reason: 'VOIDED' as const,
  }
  s.file = file
  await page.route('**' + batchPath, (r) =>
    success(r, {
      ...batch,
      status: 6,
      success_rows: 0,
      failed_rows: 0,
      total_rows: 0,
      file_count: 0,
    }),
  )
  await page.route('**' + batchPath + '/files?*', (r) =>
    success(r, { page: 1, page_size: 20, total: 1, items: [file] }),
  )
  await page.goto('/ods?batch=' + batch.id)
  await expect(button(page, '整批作废')).toBeDisabled()
  await expect(page.locator('main header:visible')).toContainText('全部作废')
  await expect(page.getByRole('row').filter({ hasText: file.file_name })).toContainText('已作废')
  await button(page, '文件详情').click()
  await expect(page.locator('main')).toContainText('历史样例')
  await expect(button(page, '作废文件')).toBeDisabled()
  await expect(history(page)).toContainText('首次导入')
  expect(s.writes).toHaveLength(0)
})

for (const message of [
  '执行中断，已达自动接续上限，请核对后重新扫描',
  '导入中断，自动恢复次数已达上限，请查看文件处理建议',
]) {
  test('接续耗尽仍按最新建议补录，异常不误导：' + message, async ({ page }) => {
    const s = await scenario(page)
    const issue = sample(prefix + '/import-errors/72')
    if (!('error_code' in issue)) throw Error('缺少异常')
    const item = {
      ...issue,
      error_code: 'EXECUTION_EXHAUSTED',
      error_message: message,
      task_id: original.id,
      error_stage: 'READ',
      error_level: 1,
      sheet_id: null,
      sheet_name: null,
      row_no: null,
      retryable: false,
    }
    await page.route('**/ods/import-errors?*', (r) =>
      success(r, { page: 1, page_size: 20, total: 1, items: [item] }),
    )
    await page.route('**/ods/import-errors/72', (r) => success(r, item))
    await openFile(page)
    await button(page, '导入异常').click()
    const list = page.getByLabel('导入异常列表', { exact: true })
    await expect(list).toContainText(/中断|恢复.*上限/)
    await expect(list).not.toContainText('重新扫描')
    await list.getByRole('button', { name: '详情' }).click()
    const dialog = page.getByRole('dialog')
    await expect(dialog).toContainText(/中断|恢复.*上限/)
    await expect(dialog).not.toContainText('重新扫描')
    await dialog.getByRole('button', { name: '关闭', exact: true }).last().click()
    await expect(dialog).toBeHidden()
    await confirm(page)
    await expect(dialog).toContainText(/失败行/)
    expect(s.writes).toHaveLength(0)
  })
}
