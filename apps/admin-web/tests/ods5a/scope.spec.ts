import { test, expect } from '../e2e/ods-api'
import {
  activate as activateTask,
  scenario as fourth,
  confirm as reimport,
  taskPath,
  pending,
  history,
} from '../e2e/ods-fourth'
import {
  button,
  confirm,
  finish,
  first,
  initial,
  open,
  other,
  scenario,
  success,
  filesPath,
  marked,
  fileURL,
  afterFile,
  empty,
  afterAll,
  begin,
  prefix,
} from './cases'

for (const status of [0, 1] as const) {
  test('文件和批次禁用活动目标 ' + status, async ({ page }) => {
    const s = await scenario(page)
    s.batch = { ...initial, status }
    s.files = [
      {
        ...first,
        status,
        scan_complete: false,
        recommended_action: null,
        action_block_reason: 'ACTIVE_TASK',
        latest_task_id: null,
      },
      other,
    ]
    await open(page, 'batch')
    await expect(button(page, '整批作废')).toBeDisabled()
    await button(page, '文件详情').first().click()
    await expect(button(page, '作废文件')).toBeDisabled()
    await expect(button(page, '重新导入')).toBeDisabled()
    expect(s.writes.length).toBe(0)
  })
}
test('同批另一文件在执行，允许单独作废已结束的文件', async ({ page }) => {
  const s = await scenario(page)
  const running = { ...other, status: 1 as const, scan_complete: false }
  s.files = [first, running]
  s.batch = { ...initial, status: 1 }
  s.post = async (r) => {
    s.files = [marked(first), running]
    s.batch = { ...afterFile, status: 1 }
    await success(r, s.files[0])
  }
  await open(page, 'batch')
  await expect(button(page, '整批作废')).toBeDisabled()
  await button(page, '文件详情').first().click()
  await (await confirm(page, 'file')).click()
  await expect(page.locator('main header:visible')).toContainText('已作废')
  await button(page, '返回批次详情').click()
  await expect(page.getByRole('row').filter({ hasText: other.file_name })).toContainText('处理中')
  expect(s.writes.length).toBe(1)
})

test('整批确认不漏过最后一页的活跃文件', async ({ page }) => {
  const s = await scenario(page)
  s.files = Array.from({ length: 101 }, (_, i) => ({
    ...other,
    id: String(1000 + i),
    file_name: '样例' + i + '.xlsx',
  }))
  s.batch = {
    ...initial,
    file_count: 101,
    status: 2,
    total_rows: 8080,
    success_rows: 8080,
    failed_rows: 0,
  }
  await open(page, 'batch')
  // 批次快照仍是已完成。末页文件在重新核对时转为执行中。
  s.files[100] = { ...s.files[100]!, status: 1 }
  const entry = button(page, '整批作废')
  await expect(entry).toBeEnabled()
  const last = page.waitForResponse(async (response) => {
    if (new URL(response.url()).pathname !== filesPath || response.status() !== 200) return false
    const { data } = await response.json()
    return data.items.some(
      (row: { id: string; status: number }) => row.id === '1100' && row.status === 1,
    )
  })
  await entry.click()
  await last
  await expect(
    page
      .getByRole('alert')
      .filter({ hasText: /正在导入|处理中|等待|活动任务/ })
      .first(),
  ).toBeVisible()
  await expect(page.getByRole('textbox', { name: /作废原因/ })).toHaveCount(0)
  await expect(button(page, '下一步')).toHaveCount(0)
  await expect(button(page, '确认整批作废')).toHaveCount(0)
  expect(s.writes.length).toBe(0)
})
test('部分作废后再次确认，范围变化必须退出旧确认', async ({ page }) => {
  const s = await scenario(page)
  await open(page, 'batch')
  const send = await confirm(page, 'batch')
  s.files = [marked(first, '较早记录'), other]
  s.batch = afterFile
  await send.click()
  await expect(page.locator('body')).toContainText(/范围.*变|状态.*变|重新确认|重新核对/)
  await expect(send).toHaveCount(0)
  expect(s.writes.length).toBe(0)
})

test('单文件确认时发生重新导入，旧确认不能发出请求', async ({ page }) => {
  const s = await fourth(page)
  await open(page, 'file')
  const send = await confirm(page, 'file')
  activateTask(s)
  await send.click()
  await expect(send).toHaveCount(0)
  await expect(button(page, '作废文件')).toBeDisabled()
  await expect.poll(() => s.reads.some((u) => u.pathname === taskPath())).toBe(true)
  expect(s.writes.length).toBe(0)
})

test('重新导入受理后立即互斥，原第四片跟踪仍生效', async ({ page }) => {
  const s = await fourth(page)
  s.post = async (r) => {
    activateTask(s)
    await success(r, pending, 202)
  }
  await open(page, 'file')
  await expect(button(page, '作废文件')).toBeEnabled()
  await (await reimport(page)).click()
  await expect(page.getByRole('dialog')).toContainText('已受理')
  await page.keyboard.press('Escape')
  await expect(history(page)).toContainText(pending.id)
  await expect(button(page, '作废文件')).toBeDisabled()
  await expect(button(page, '重新导入')).toBeDisabled()
  expect(s.writes.length).toBe(1)
})

test('重新导入待核实时同文件和整批互斥', async ({ page }) => {
  const s = await fourth(page)
  await open(page, 'file')
  await (await reimport(page)).click()
  await expect(button(page, '重新核对')).toBeEnabled()
  await expect(button(page, '作废文件')).toBeDisabled()
  await button(page, '返回批次详情').click()
  await expect(page.getByLabel('批次文件列表', { exact: true })).toBeVisible()
  await expect(button(page, '整批作废')).toBeDisabled()
  expect(s.writes.length).toBe(1)
})

test('最后一份文件单独作废后，批次归零并保持历史可查', async ({ page }) => {
  const s = await scenario(page)
  s.files = [first, marked(other)]
  s.batch = { ...initial, file_count: 1, success_rows: 98, total_rows: 100 }
  s.post = async (r) => {
    s.files = [marked(first), marked(other)]
    s.batch = empty
    s.summary = afterAll
    await success(r, s.files[0])
  }
  await open(page, 'file')
  await (await confirm(page, 'file')).click()
  await expect(page.locator('main header:visible')).toContainText('已作废')
  await button(page, '返回批次详情').click()
  await expect(page.locator('main header:visible')).toContainText('全部作废')
  await expect(button(page, '整批作废')).toBeDisabled()
  await expect(page.getByLabel('批次文件列表', { exact: true }).locator('tbody tr')).toHaveCount(2)
  expect(s.writes.length).toBe(1)
})

test('异常页原位刷新，仍为未解决，切回文件可看原任务', async ({ page }) => {
  const s = await scenario(page)
  let after = -1
  s.post = async (r) => {
    after = s.reads.length
    await success(r, finish(s, 'file'))
  }
  await page.goto(fileURL + '&view=issues')
  const list = page.getByLabel('导入异常列表', { exact: true })
  await expect(list).toContainText('未解决')
  await (await confirm(page, 'file')).click()
  await expect(page.locator('main header:visible')).toContainText('已作废')
  expect(after).toBeGreaterThanOrEqual(0)
  await expect
    .poll(() =>
      s.reads
        .slice(after)
        .some(
          (u) => u.pathname === prefix + '/import-errors' && u.searchParams.get('file_id') === '31',
        ),
    )
    .toBe(true)
  await expect(list).toContainText('未解决')
  await button(page, '文件详情').click()
  await expect(history(page)).toContainText('首次导入')
})

test('取消时清除输入，窄屏与暗色的风险确认可操作', async ({ page }) => {
  const s = await scenario(page)
  await open(page, 'batch')
  await button(page, '切换到暗色主题').click()
  await page.setViewportSize({ width: 390, height: 840 })
  const { input, next, dialog } = await begin(page, 'batch')
  await input.fill('模拟'.repeat(120))
  await next.click()
  await expect(dialog).toContainText(/不能撤销|无法撤销|不可撤销/)
  await expect(button(page, '确认整批作废')).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
  await button(page, '整批作废').click()
  await expect(input).toHaveValue('')
  expect(s.writes.length).toBe(0)
})
