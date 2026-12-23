import type { Page } from '@playwright/test'
import { expect, test, prefix, success } from './ods-api'
import {
  activate,
  batchPath,
  button,
  childId,
  confirm,
  detail,
  done,
  filePath,
  fileURL,
  history,
  openFile,
  parentId,
  pending,
  readCount,
  sample,
  scenario,
  taskPath,
  type Scenario,
} from './ods-fourth'
import { mockRead } from '../../src/api/ods/sample'

// 初始样例：第 28、48 行未写入，文件 98/100、批次 178/180、全局 338/340。
// 固定两行补录完成后的服务端响应，禁止前端通过累加任务计算累计结果。
async function results(page: Page, s: Scenario) {
  let complete = false
  const sheet = sample(prefix + '/sheets/41')
  const batch = sample(batchPath)
  const issue = sample(prefix + '/import-errors/72')
  if (!('sheet_no' in sheet) || !('batch_no' in batch) || !('error_code' in issue))
    throw Error('缺少样例')
  const finalSheet = { ...sheet, status: 2, success_rows: 80, failed_rows: 0 }
  const finalBatch = { ...batch, status: 2, success_rows: 180, failed_rows: 0 }
  const resolved: typeof issue = {
    ...issue,
    status: 1,
    retryable: false,
    task_id: parentId,
    resolved_task_id: childId,
    resolved_at: done.finished_at,
  }
  const reads: URL[] = []
  await page.route('**/api/v1/ods/**', async (r) => {
    const url = new URL(r.request().url())
    const path = url.pathname
    if (
      path === prefix + '/institution-options' ||
      !complete ||
      r.request().method() !== 'GET' ||
      path === filePath ||
      path === filePath + '/tasks' ||
      path.startsWith(prefix + '/import-tasks/')
    )
      return r.fallback()
    reads.push(url)
    if (path === batchPath) return success(r, finalBatch)
    if (path === prefix + '/sheets/41') return success(r, finalSheet)
    if (path === prefix + '/import-errors/72') return success(r, resolved)
    const old = mockRead(url)
    if ('batch_count' in old) return success(r, { ...old, success_rows: 340, failed_rows: 0 })
    if ('items' in old && 'next_cursor' in old) {
      // 补录行进入当前屏幕时重新取回原值，不能只更新统计。
      if (url.searchParams.get('start_row') === '28') {
        return success(r, {
          ...old,
          items: [
            {
              ...old.items[0]!,
              id: '4128',
              row_no: 28,
              raw_data: old.columns.map((c) => '补录样例' + c.column_no),
            },
            ...old.items.slice(0, 19),
          ],
          next_cursor: 'sample-48',
        })
      }
      return success(r, old)
    }
    if ('items' in old) {
      if (path === prefix + '/import-batches')
        return success(r, {
          ...old,
          items: old.items.map((b) => ('batch_no' in b && b.id === batch.id ? finalBatch : b)),
        })
      if (path === batchPath + '/files')
        return success(r, {
          ...old,
          items: old.items.map((f) => ('file_name' in f && f.id === '31' ? s.file : f)),
        })
      if (path === filePath + '/sheets')
        return success(r, {
          ...old,
          items: old.items.map((t) => ('sheet_no' in t && t.id === '41' ? finalSheet : t)),
        })
      if (path === prefix + '/import-errors') {
        const items = old.items.flatMap((i) => {
          if (!('error_code' in i)) throw Error('缺少异常')
          if (i.severity === 2) return [i]
          return url.searchParams.get('status') === '0'
            ? []
            : [{ ...resolved, id: i.id, row_no: i.row_no }]
        })
        return success(r, { ...old, total: items.length, items })
      }
    }
    return r.fallback()
  })
  return {
    reads,
    finish() {
      s.tasks[0] = done
      s.file = {
        ...detail,
        latest_task_id: childId,
        status: 2,
        success_rows: 100,
        failed_rows: 0,
        recommended_action: null,
        action_block_reason: 'NO_ACTION',
      }
      complete = true
    },
  }
}

test('补录受理后关闭弹窗，终态刷新文件、工作表、历史、异常、批次和概览', async ({ page }) => {
  await page.clock.install()
  const s = await scenario(page)
  const data = await results(page, s)
  s.post = async (r) => {
    activate(s)
    await success(r, pending, 202)
  }
  await page.goto('/ods')
  const metrics = page.getByLabel('有效数据概览')
  await expect(metrics).toContainText('338')
  await page.getByLabel('批次名称').fill('随访')
  await button(page, '查询').click()
  await expect(button(page, '门诊记录增量')).toHaveCount(0)
  await button(page, '十二月随访汇总').click()
  await button(page, '文件详情').first().click()
  const sheet = page
    .getByLabel('工作表列表', { exact: true })
    .getByRole('row')
    .filter({ hasText: '记录明细' })
  await expect(sheet.locator('td.num')).toHaveText(['78', '2'])
  await (await confirm(page)).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('已受理')
  await expect.poll(() => readCount(s, taskPath())).toBeGreaterThan(0)
  await expect(dialog).toContainText(/等待/)
  await dialog.getByRole('button', { name: '关闭', exact: true }).last().click()
  await expect(dialog).toBeHidden()
  data.finish()
  await page.clock.fastForward(90000)
  await expect(sheet.locator('td.num')).toHaveText(['80', '0'])
  const cumulative = page.getByLabel('文件当前累计结果', { exact: true })
  await expect(cumulative).toContainText(/成功[^\d]*100/)
  await expect(cumulative).toContainText(/未解决失败行\s*0/)
  await expect(button(page, '重新导入')).toBeDisabled()
  const rows = history(page).locator('tbody tr')
  await expect(rows).toHaveCount(2)
  await expect(rows.first()).toContainText(childId)
  await expect(rows.first().getByText(/^(导入)?成功$/)).toBeVisible()
  await expect(rows.last()).toContainText(parentId)
  await expect(rows.last()).toContainText('部分成功')
  await rows.last().getByRole('button', { name: /查看/ }).click()
  await expect(dialog).toContainText(/成功\s*98/)
  await expect(dialog).toContainText(/失败\s*2/)
  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
  await button(page, '导入异常').click()
  const issue = page
    .getByLabel('导入异常列表', { exact: true })
    .getByRole('row')
    .filter({ hasText: '第 28 行' })
  await expect(issue).toContainText('已解决')
  await issue.getByRole('button', { name: '详情' }).click()
  await expect(dialog).toContainText(childId)
  await expect(dialog).not.toContainText('未解决，可重试')
  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
  await button(page, '返回批次详情').click()
  await expect(page.locator('main header:visible').getByText(/^(导入)?成功$/)).toBeVisible()
  const file = page
    .getByLabel('批次文件列表', { exact: true })
    .getByRole('row')
    .filter({ hasText: detail.file_name })
  await expect(file.locator('td.num')).toHaveText(['3', '100', '0'])
  await expect(
    page.getByText('成功行数', { exact: false }).filter({ hasText: '180' }).first(),
  ).toBeVisible()
  await button(page, '返回导入批次').click()
  await expect(metrics).toContainText(/成功导入\s*340/)
  await expect(metrics).toContainText(/未解决失败行\s*0/)
  await expect(page.getByLabel('批次名称')).toHaveValue('随访')
  const batch = page
    .getByLabel('导入批次列表', { exact: true })
    .getByRole('row')
    .filter({ hasText: '十二月随访汇总' })
  await expect(batch.locator('td.num')).toHaveText(['2', '180', '0'])
  expect(data.reads.some((u) => u.searchParams.get('batch_name') === '随访')).toBe(true)
  expect(s.writes).toHaveLength(1)
})

test('任务在原始记录页结束，手动重新加载工作表和原始行，重新定位可见补录值', async ({ page }) => {
  await page.clock.install()
  const s = await scenario(page)
  activate(s)
  const data = await results(page, s)
  await openFile(page, fileURL + '&view=raw&sheet=41&row=28')
  await expect(page.getByText(/第 28 行未返回原始记录/)).toBeVisible()
  await expect.poll(() => readCount(s, taskPath())).toBeGreaterThan(0)
  data.finish()
  await page.clock.fastForward(90000)
  const reload = button(page, '重新读取原始记录')
  await expect(reload).toBeVisible()
  expect(data.reads.filter((u) => u.pathname.includes('/sheets/'))).toEqual([])
  await reload.click()
  for (const path of ['/sheets/41', '/sheets/41/records'])
    await expect.poll(() => data.reads.some((u) => u.pathname === prefix + path)).toBe(true)
  await expect(page.getByText(/第 28 行未返回原始记录/)).toHaveCount(0)
  await page.getByLabel('Excel 原行号').fill('28')
  await button(page, '定位行').click()
  await expect(page.getByLabel('原始记录', { exact: true })).toContainText('补录样例1')
  expect(s.writes).toHaveLength(0)
})

test('补录期间保持在异常列表，任务结束后原位更新解决状态与解决任务', async ({ page }) => {
  await page.clock.install()
  const s = await scenario(page)
  activate(s)
  const data = await results(page, s)
  await openFile(page, fileURL + '&view=issues')
  const list = page.getByLabel('导入异常列表', { exact: true })
  const row = list.getByRole('row').filter({ hasText: '第 28 行' })
  await expect(row.getByText('未解决', { exact: true })).toBeVisible()
  await expect.poll(() => readCount(s, taskPath())).toBeGreaterThan(0)
  data.finish()
  await page.clock.fastForward(90000)
  await expect(row.getByText('已解决', { exact: true })).toBeVisible()
  expect(
    data.reads.some(
      (u) => u.pathname === prefix + '/import-errors' && u.searchParams.get('file_id') === '31',
    ),
  ).toBe(true)
  await expect(
    list.getByRole('row').filter({ hasText: '质量提示' }).getByText('未解决', { exact: true }),
  ).toBeVisible()
  await row.getByRole('button', { name: '详情' }).click()
  await expect(page.getByRole('dialog')).toContainText(childId)
  expect(s.writes).toHaveLength(0)
})

test('任务成功但其他表结构阻断，文件仍为部分成功且禁止再次提交', async ({ page }) => {
  const s = await scenario(page)
  s.tasks.unshift(done)
  s.file = {
    ...detail,
    latest_task_id: childId,
    success_rows: 100,
    failed_rows: 0,
    recommended_action: null,
    action_block_reason: 'STRUCTURE_ERROR',
  }
  await openFile(page)
  await expect(page.locator('main header:visible')).toContainText('部分成功')
  await expect(history(page).locator('tbody tr').first()).toContainText('失败行重试')
  await expect(history(page).locator('tbody tr').first()).not.toContainText('部分成功')
  await expect(
    history(page)
      .locator('tbody tr')
      .first()
      .getByText(/^(导入)?成功$/),
  ).toBeVisible()
  await expect(page.locator('main')).toContainText(/结构|字段字典/)
  await expect(button(page, '重新导入')).toBeDisabled()
  expect(s.writes).toHaveLength(0)
})
