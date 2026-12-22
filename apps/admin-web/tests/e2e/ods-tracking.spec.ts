import type { Page } from '@playwright/test'
import { test, expect, success, prefix } from './ods-api'
import { failure } from './auth-api'
import {
  activate,
  button,
  childId,
  detail,
  done,
  end,
  filePath,
  history,
  openFile,
  original,
  parentId,
  pending,
  readCount,
  scenario,
  start,
  taskPath,
  type Task,
} from './ods-fourth'

// 从浏览器请求观察，包含被更高优先级路由拦截、取消和失败的请求。
function observeTracking(page: Page) {
  const paths: string[] = []
  page.on('request', (r) => {
    const path = new URL(r.url()).pathname
    if (
      path === filePath ||
      path === filePath + '/tasks' ||
      path.startsWith(prefix + '/import-tasks/')
    )
      paths.push(path)
  })
  return paths
}
async function checkStopped(page: Page, paths: string[]) {
  const before = paths.length
  // 两个时段都检查，覆盖慢速等待和一次回调结束后再次排定的跟踪。
  for (const ms of [90000, 120000]) {
    await page.clock.fastForward(ms)
    await page.evaluate(
      () =>
        new Promise<void>((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
        ),
    )
    expect(paths.slice(before)).toEqual([])
  }
}

for (const [reason, label] of [
  ['WAITING_TIMEOUT', /等待.*(过长|超时)/],
  ['DISPATCH_EXHAUSTED', /多次.*(启动|尝试)|未能启动/],
] as const) {
  test('未开始即终止，详情展示公开原因 ' + reason, async ({ page }) => {
    const s = await scenario(page)
    s.tasks = [
      {
        ...pending,
        task_type: 0,
        retry_count: 0,
        id: parentId,
        parent_task_id: null,
        total_rows: null,
        progress_percent: null,
        status: 4,
        finished_at: end,
        next_dispatch_at: null,
        dispatch_error_code: reason,
      },
    ]
    s.file = {
      ...detail,
      status: 4,
      scan_complete: false,
      total_rows: 0,
      success_rows: 0,
      failed_rows: 0,
      recommended_action: 'RESCAN',
    }
    await openFile(page)
    await history(page).getByRole('button', { name: /查看/ }).first().click()
    const dialog = page.getByRole('dialog')
    await expect(dialog).toContainText(label)
    await expect(dialog).not.toContainText(/DISPATCH_|WAITING_|RabbitMQ|心跳|租约|%/)
    expect(s.writes).toHaveLength(0)
  })
}

test('同一等待任务复查不重复创建，运行后结束，停止轮询', async ({ page, api }) => {
  api.identity.expires_at = '2026-12-21T11:04:05Z'
  await page.clock.install({ time: new Date(start) })
  const paths = observeTracking(page)
  const s = await scenario(page)
  const waiting: Task = {
    ...pending,
    id: parentId,
    parent_task_id: null,
    task_type: 0,
    retry_count: 0,
    total_rows: null,
    progress_percent: null,
  }
  s.tasks = [waiting]
  s.file = {
    ...detail,
    scan_complete: false,
    status: 0,
    action_block_reason: 'ACTIVE_TASK',
    recommended_action: null,
    success_rows: 0,
    failed_rows: 0,
    total_rows: 0,
  }
  await openFile(page)
  await history(page).getByRole('button', { name: /查看/ }).first().click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText(/等待/)
  await expect(dialog).toContainText(/11:05:06/)
  await expect(dialog).toContainText(/自动|无需/)
  await expect(dialog).not.toContainText(/%|保证|心跳|租约|RabbitMQ/)
  const opened = paths.length
  await page.clock.runFor(4000)
  expect(paths.length - opened).toBeLessThanOrEqual(1)
  const waitBefore = readCount(s, taskPath(parentId))
  s.tasks[0] = { ...waiting, next_dispatch_at: '2026-12-21T03:06:30Z' }
  await page.clock.fastForward(65000)
  await expect(dialog).toContainText('11:06:30')
  expect(readCount(s, taskPath(parentId)) - waitBefore).toBe(1)
  expect(paths.length - opened).toBeLessThanOrEqual(3)
  await dialog.getByRole('button', { name: '关闭', exact: true }).last().click()
  await expect(dialog).toBeHidden()
  const closed = paths.length
  const before = readCount(s, taskPath(parentId))
  s.tasks = [
    {
      ...waiting,
      status: 1,
      started_at: start,
      next_dispatch_at: null,
      processed_rows: 37,
      success_rows: 37,
      current_sheet_name: '记录明细',
    },
  ]
  s.file.status = 1
  await page.clock.fastForward(70000)
  await expect.poll(() => readCount(s, taskPath(parentId))).toBeGreaterThan(before)
  await expect(page.locator('main')).toContainText(/已处理\s*37/)
  expect(readCount(s, taskPath(parentId)) - before).toBe(1)
  expect(paths.length - closed).toBeLessThanOrEqual(3)
  await expect(history(page).locator('tbody tr')).toHaveCount(1)
  const running = readCount(s, taskPath(parentId))
  s.tasks[0] = { ...s.tasks[0]!, processed_rows: 38, success_rows: 38 }
  await page.clock.fastForward(6000)
  await expect(page.locator('main')).toContainText(/已处理\s*38/)
  expect(readCount(s, taskPath(parentId)) - running).toBe(1)
  s.tasks = [
    {
      ...original,
      created_at: start,
      started_at: start,
      finished_at: end,
      success_rows: 100,
      status: 2,
      failed_rows: 0,
    },
  ]
  s.file = {
    ...detail,
    status: 2,
    success_rows: 100,
    failed_rows: 0,
    recommended_action: null,
    action_block_reason: 'NO_ACTION',
  }
  await page.clock.fastForward(12000)
  await expect(
    history(page)
      .locator('tbody tr')
      .getByText(/^(导入)?成功$/),
  ).toBeVisible()
  await expect(history(page).locator('tbody tr')).toHaveCount(1)
  await expect(button(page, '重新导入')).toBeDisabled()
  await expect(page.locator('main header:visible').getByText(/^(导入)?成功$/)).toBeVisible()
  await checkStopped(page, paths)
  await expect(page.getByRole('heading', { name: detail.file_name })).toBeVisible()
  expect(s.writes).toHaveLength(0)
})

for (const type of [1, 2] as const) {
  test('任务中断后跟踪关联任务，按真实类型保留两代历史 ' + type, async ({ page }) => {
    const paths = observeTracking(page)
    const s = await scenario(page)
    await page.clock.install()
    const previous: Task = {
      ...pending,
      status: 1,
      started_at: start,
      next_dispatch_at: null,
      processed_rows: 1,
      success_rows: 1,
      progress_percent: 50,
      ...(type === 2
        ? {
            task_type: 0,
            parent_task_id: null,
            total_rows: null,
            progress_percent: null,
            retry_count: 0,
          }
        : {}),
    }
    if (type === 2) s.tasks = []
    activate(s, previous)
    s.file.scan_complete = type === 1
    await openFile(page)
    await expect(history(page)).toContainText(childId)
    await expect.poll(() => readCount(s, taskPath())).toBeGreaterThan(0)
    await expect(page.locator('main')).toContainText(/已处理\s*1\s*行/)
    s.tasks[0] = { ...previous, status: 3, finished_at: end }
    const next: Task = {
      ...pending,
      id: '18446744073709551612',
      parent_task_id: childId,
      task_type: type,
      created_at: end,
      next_dispatch_at: end,
      retry_count: previous.retry_count,
      total_rows: type === 1 ? 1 : null,
      progress_percent: type === 1 ? 0 : null,
    }
    activate(s, next)
    await page.clock.fastForward(12000)
    await expect.poll(() => readCount(s, taskPath(next.id))).toBeGreaterThan(0)
    const rows = history(page).locator('tbody tr')
    const successor = rows.first()
    await expect(successor).toContainText(next.id)
    await expect(successor).toContainText(type === 1 ? '失败行重试' : '整文件重扫')
    await expect(rows.nth(1)).toContainText('部分成功')
    await expect(rows.nth(1)).toContainText(childId)
    await expect(button(page, '重新导入')).toBeDisabled()
    await expect(page.locator('main')).toContainText(/无需.*(操作|提交|干预)|自动.*处理/)
    await expect(history(page)).not.toContainText(/人工|自动恢复|手动|系统发起/)
    await successor.getByRole('button', { name: /查看/ }).click()
    const dialog = page.getByRole('dialog')
    await expect(dialog).toContainText(childId)
    await expect(dialog).not.toContainText(/人工|自动恢复|手动|系统发起/)
    await page.keyboard.press('Escape')
    await expect(dialog).toBeHidden()
    await button(page, '返回批次详情').click()
    await expect(page.getByRole('heading', { name: '十二月随访汇总' })).toBeVisible()
    await expect(page.getByLabel('批次文件列表', { exact: true })).toBeVisible()
    await checkStopped(page, paths)
    expect(s.writes).toHaveLength(0)
  })
}

test('历史分页与最新任务独立，首次、重扫及重试均可查，不根据时间或次数标来源', async ({ page }) => {
  const s = await scenario(page)
  const tasks: Task[] = Array.from({ length: 21 }, (_, i) => ({
    ...done,
    id: String(101 + i),
    parent_task_id: i ? String(100 + i) : null,
    task_type: i === 0 ? 0 : i % 2 ? 2 : 1,
    status: i === 20 ? 2 : 3,
    retry_count: i % 2 ? 0 : 1,
  }))
  s.tasks = tasks.reverse()
  s.file = {
    ...detail,
    status: 2,
    latest_task_id: '121',
    success_rows: 100,
    failed_rows: 0,
    recommended_action: null,
    action_block_reason: 'NO_ACTION',
  }
  await openFile(page)
  const list = history(page)
  const first = list.locator('tbody tr').first()
  await expect(first).toContainText('失败行重试')
  await expect(list.locator('tbody tr').nth(1)).toContainText('整文件重扫')
  await expect(list).not.toContainText(/人工|自动恢复|手动|系统发起/)
  await first.getByRole('button', { name: /查看/ }).click()
  const d = page.getByRole('dialog')
  await expect(d).toContainText(/前序.*120|原任务.*120/)
  await expect(d).toContainText('11:04:05')
  await expect(d).toContainText('11:14:15')
  await expect(d).toContainText(/成功\s*2/)
  await expect(d).toContainText(/失败\s*0/)
  await page.keyboard.press('Escape')
  await expect(d).toBeHidden()
  await list.locator('..').getByRole('button', { name: '下一页' }).click()
  await expect(list).toContainText('首次导入')
  await expect(list).toContainText('101')
  expect(
    s.reads.some((u) => u.pathname === filePath + '/tasks' && u.searchParams.get('page') === '2'),
  ).toBe(true)
})

test('切换文件后迟到响应不覆盖当前对象', async ({ page }) => {
  const s = await scenario(page)
  activate(s)
  let release!: () => void
  const gate = new Promise<void>((resolve) => {
    release = resolve
  })
  let seen = false
  await page.route('**' + taskPath(), async (r) => {
    seen = true
    await gate
    await success(r, { ...pending, status: 1, started_at: start, current_sheet_name: '旧文件样例' })
  })
  await page.clock.install()
  await page.goto('/ods?batch=' + detail.batch_id)
  await expect(page.getByLabel('批次文件列表', { exact: true })).toBeVisible()
  await button(page, '文件详情').first().click()
  try {
    await expect.poll(() => seen).toBe(true)
    await button(page, '返回批次详情').click()
    await button(page, '文件详情').nth(1).click()
    await expect(page.getByRole('heading', { name: '就诊档案_12.xls' })).toBeVisible()
  } finally {
    release()
  }
  await page.clock.fastForward(60000)
  await expect(page.locator('main')).not.toContainText(/旧文件样例|18446744073709551611/)
  expect(s.writes).toHaveLength(0)
})

test('正在跟踪时任务查询返回 401，同一页面会话失效，清空内容并停止全部跟踪', async ({
  page,
  api,
}) => {
  await page.clock.install()
  const s = await scenario(page)
  activate(s, { ...pending, status: 1, started_at: start, next_dispatch_at: null })
  const paths = observeTracking(page)
  await openFile(page)
  await history(page).getByRole('button', { name: /查看/ }).first().click()
  await expect(page.getByRole('dialog')).toContainText(childId)
  await expect.poll(() => readCount(s, taskPath())).toBeGreaterThan(0)
  let reloads = 0,
    unauthorized = 0
  page.on('domcontentloaded', () => {
    reloads++
  })
  await page.route('**' + taskPath(), async (r) => {
    api.signedIn = false
    unauthorized++
    await failure(r, 401, 'AUTH_UNAUTHORIZED')
  })
  await page.clock.fastForward(10000)
  await expect(page).toHaveURL(/\/login/)
  await expect(page.locator('body')).not.toContainText(detail.file_name)
  await expect(page.locator('body')).not.toContainText(childId)
  await checkStopped(page, paths)
  expect(unauthorized).toBe(1)
  expect(reloads).toBe(0)
  expect(s.writes).toHaveLength(0)
})
