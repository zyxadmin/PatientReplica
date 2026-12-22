import { test, expect, success } from './ods-api'
import { failure, checkStorage } from './auth-api'
import {
  activate,
  button,
  childId,
  confirm,
  filePath,
  history,
  openFile,
  parentId,
  pending,
  original,
  end,
  readCount,
  scenario,
  taskPath,
} from './ods-fourth'

for (const [action, path, type, scope] of [
  ['RETRY_FAILED_ROWS', 'retry-failed-rows', 1, /仅.*失败行|只.*失败行/],
  ['RESCAN', 'rescan', 2, /重新扫描.*原始文件|扫描完整文件/],
] as const) {
  test(action + ' 最新建议、取消、连续确认、空体、前序精度及受理跟踪', async ({ page, api }) => {
    const s = await scenario(page)
    // 相同的部分成功和非零失败数，两种后端建议必须走不同路径。
    s.file.recommended_action = action
    if (type === 2) {
      s.file.scan_complete = false
      s.tasks[0] = {
        ...s.tasks[0]!,
        scan_complete: false,
        total_rows: null,
        progress_percent: null,
      }
    }
    let release!: () => void
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    const task = {
      ...pending,
      task_type: type,
      ...(type === 2 ? { total_rows: null, progress_percent: null, retry_count: 0 } : {}),
    }
    s.post = async (r) => {
      await gate
      activate(s, task)
      await success(r, task, 202)
    }
    await openFile(page)
    const actionButton = button(page, '重新导入')
    await expect(actionButton).toHaveCount(1)
    await expect(button(page, '作废文件')).toBeDisabled()
    for (const name of ['重试失败行', '整文件重扫']) await expect(button(page, name)).toHaveCount(0)
    const initial = readCount(s, filePath)
    await confirm(page)
    await expect.poll(() => readCount(s, filePath)).toBeGreaterThan(initial)
    const dialog = page.getByRole('dialog')
    await expect(dialog).toContainText(s.file.file_name)
    await expect(dialog).toContainText(scope)
    await expect(dialog).toContainText(/保留|不覆盖/)
    await expect(dialog.getByRole('radio')).toHaveCount(0)
    await dialog.getByRole('button', { name: '取消' }).click()
    await expect(dialog).toBeHidden()
    expect(s.writes).toHaveLength(0)
    const send = await confirm(page)
    try {
      await send.evaluate((el) => {
        if (!(el instanceof HTMLButtonElement)) throw Error('缺少确认按钮')
        el.click()
        el.click()
      })
      await expect.poll(() => s.writes.length).toBe(1)
      await expect(send).toBeDisabled()
      await page.keyboard.press('Escape')
      await expect(dialog).toBeVisible()
      const req = s.writes[0]!
      expect(req.url()).toBe(
        'http://127.0.0.1:5178' + filePath + '/' + path + '?expected_latest_task_id=' + parentId,
      )
      expect(req.headers()['x-csrf-token']).toBe(api.identity.csrf_token)
      expect(req.postData()).toBeNull()
    } finally {
      release()
    }
    await expect(dialog).toContainText(/已受理/)
    await expect(dialog).not.toContainText(/导入成功|重试成功|重扫成功|已完成/)
    await expect.poll(() => readCount(s, taskPath())).toBeGreaterThan(0)
    await expect(dialog).toContainText(childId)
    await dialog.getByRole('button', { name: '关闭', exact: true }).last().click()
    await expect(history(page)).toContainText(childId)
    await expect(history(page)).toContainText(parentId)
    await expect(actionButton).toBeDisabled()
    await checkStorage(page, api.identity.csrf_token, s.file.file_name)
    expect(s.writes).toHaveLength(1)
  })
}

test('打开时建议已失效，不能沿用旧建议提交', async ({ page }) => {
  const s = await scenario(page)
  await openFile(page)
  const action = button(page, '重新导入')
  await expect(action).toBeEnabled()
  activate(s)
  await action.click()
  await expect.poll(() => readCount(s, filePath)).toBeGreaterThan(1)
  await expect(action).toBeDisabled()
  await expect(page.getByRole('button', { name: '确认重新导入' })).toHaveCount(0)
  await expect(page.locator('main')).toContainText(/等待|处理中|正在导入/)
  expect(s.writes).toHaveLength(0)
})

test('重新核对时已有一次重扫，最新建议转为补录，只能确认新范围并提交新前序', async ({ page }) => {
  const s = await scenario(page)
  s.file = { ...s.file, scan_complete: false, recommended_action: 'RESCAN' }
  s.tasks = [{ ...original, scan_complete: false, total_rows: null, progress_percent: null }]
  await openFile(page)
  await expect(history(page)).toContainText(parentId)
  const dialog = page.getByRole('dialog')
  await confirm(page)
  await expect(dialog).toContainText(/重新扫描.*原始文件|扫描完整文件/)
  await dialog.getByRole('button', { name: '取消' }).click()
  await expect(dialog).toBeHidden()
  // 在本页未刷新时，另一人重扫结束，文件完整但仍有两行写入失败。
  s.tasks.unshift({
    ...original,
    id: childId,
    task_type: 2,
    parent_task_id: parentId,
    finished_at: end,
  })
  s.file = {
    ...s.file,
    latest_task_id: childId,
    scan_complete: true,
    recommended_action: 'RETRY_FAILED_ROWS',
  }
  const next = {
    ...pending,
    id: '18446744073709551612',
    parent_task_id: childId,
    created_at: end,
    next_dispatch_at: end,
  }
  s.post = async (r) => {
    activate(s, next)
    await success(r, next, 202)
  }
  const before = readCount(s, filePath)
  const send = await confirm(page)
  await expect.poll(() => readCount(s, filePath)).toBeGreaterThan(before)
  await expect(dialog).toContainText(/仅.*失败行|只.*失败行/)
  await expect(dialog).not.toContainText(/重新扫描|整文件重扫/)
  expect(s.writes).toHaveLength(0)
  await send.click()
  await expect(dialog).toContainText('已受理')
  await expect.poll(() => readCount(s, taskPath(next.id))).toBeGreaterThan(0)
  expect(s.writes.map((r) => r.url())).toEqual([
    'http://127.0.0.1:5178' + filePath + '/retry-failed-rows?expected_latest_task_id=' + childId,
  ])
  expect(s.writes[0]!.postData()).toBeNull()
})

test('并发 409 后重新读取文件及任务历史，旧确认失效', async ({ page }) => {
  const s = await scenario(page)
  s.post = async (r) => {
    activate(s)
    await failure(r, 409, 'ODS_RETRY_UNAVAILABLE')
  }
  await openFile(page)
  await expect(history(page)).toContainText(parentId)
  const send = await confirm(page)
  const before = s.reads.length
  await send.click()
  await expect.poll(() => s.writes[0]?.url()).toContain('expected_latest_task_id=' + parentId)
  await expect(page.locator('body')).toContainText(/冲突|状态.*变化|已变更/)
  for (const path of [filePath, filePath + '/tasks'])
    await expect.poll(() => s.reads.slice(before).some((u) => u.pathname === path)).toBe(true)
  await expect(history(page)).toContainText(childId)
  await expect(button(page, '重新导入')).toBeDisabled()
  await expect(send).toHaveCount(0)
  await expect(page.locator('body')).not.toContainText('private-server-detail')
  expect(s.writes).toHaveLength(1)
})

for (const [label, bad] of [
  ['文件', { file_id: '32' }],
  ['类型', { task_type: 2 }],
  ['前序', { parent_task_id: '18446744073709551609' }],
  ['任务未变', { id: parentId }],
] as const) {
  test('202 回执不匹配时核查历史，禁止误跟踪：' + label, async ({ page }) => {
    const s = await scenario(page)
    s.post = (r) => success(r, { ...pending, ...bad }, 202)
    await openFile(page)
    await expect(history(page)).toContainText(parentId)
    const send = await confirm(page)
    const before = readCount(s, filePath + '/tasks')
    await send.click()
    await expect(page.locator('body')).toContainText(/核实|核对|结果未知|无法确认/)
    await expect.poll(() => readCount(s, filePath + '/tasks')).toBeGreaterThan(before)
    await expect(page.locator('body')).not.toContainText(/任务已受理|导入成功/)
    expect(readCount(s, taskPath())).toBe(0)
    expect(s.writes).toHaveLength(1)
  })
}

for (const [status, code, feedback] of [
  [422, 'VALIDATION_ERROR', /参数|请求无效/],
  [403, 'FORBIDDEN', /权限/],
  [404, 'ODS_NOT_FOUND', /不可用|不存在/],
  [503, 'ODS_NOT_READY', /未就绪|未开放/],
] as const) {
  test('拒绝受理 ' + status + '，反馈安全且不重复写入', async ({ page }) => {
    const s = await scenario(page)
    s.post = (r) => failure(r, status, code)
    await openFile(page)
    await (await confirm(page)).click()
    await expect(page.getByRole('alert').filter({ hasText: feedback }).first()).toBeVisible()
    await expect(page.locator('body')).not.toContainText(/private-server-detail|已受理/)
    expect(s.writes).toHaveLength(1)
  })
}

for (const kind of ['超时后已入库', '超时未查到', '503', '500'] as const) {
  test(kind + '，先查历史，核实期间及关闭后不重发', async ({ page }) => {
    const s = await scenario(page)
    s.post = async (r) => {
      if (kind === '超时后已入库') activate(s)
      if (kind === '503' || kind === '500') return failure(r, Number(kind), 'ODS_UNAVAILABLE')
      return r.abort('timedout')
    }
    await page.clock.install()
    await openFile(page)
    await expect(history(page)).toContainText(parentId)
    const send = await confirm(page)
    const before = s.reads.length
    await send.click()
    await expect
      .poll(() => s.reads.slice(before).some((u) => u.pathname === filePath + '/tasks'))
      .toBe(true)
    if (kind === '超时后已入库') {
      await expect.poll(() => readCount(s, taskPath())).toBeGreaterThan(0)
      await expect(page.locator('body')).toContainText(childId)
    } else {
      await expect(page.locator('body')).toContainText(/核实|核对|未知|无法确认/)
      await expect(page.locator('body')).not.toContainText('任务已受理')
    }
    await expect(send).toHaveCount(0)
    const close = page.getByRole('dialog').getByRole('button', { name: '关闭', exact: true }).last()
    if (await close.isVisible()) await close.click()
    await page.clock.fastForward(60000)
    await expect(button(page, '重新导入')).toBeDisabled()
    expect(s.writes).toHaveLength(1)
  })
}

test('202 后读取失败，只重查受理任务，不重复 POST', async ({ page }) => {
  const s = await scenario(page)
  s.post = async (r) => {
    activate(s)
    await success(r, pending, 202)
  }
  await page.route('**' + taskPath(), (r) => failure(r, 503, 'ODS_NOT_READY'), { times: 1 })
  await openFile(page)
  await (await confirm(page)).click()
  const alert = page
    .getByRole('alert')
    .filter({ hasText: /未就绪|暂不可用|加载失败/ })
    .first()
  await expect(alert).toBeVisible()
  await alert.getByRole('button', { name: /重试|重新查询/ }).click()
  await expect.poll(() => readCount(s, taskPath())).toBeGreaterThan(0)
  await expect(page.getByRole('dialog')).toContainText(/等待/)
  expect(s.writes).toHaveLength(1)
})

test('提交期间登录失效，清除受保护内容、停止核查且不重发', async ({ page, api }) => {
  const s = await scenario(page)
  await page.clock.install()
  s.post = async (r) => {
    api.signedIn = false
    await failure(r, 401, 'AUTH_UNAUTHORIZED')
  }
  await openFile(page)
  await (await confirm(page)).click()
  await expect(page).toHaveURL(/\/login/)
  const reads = s.reads.length
  await page.clock.fastForward(60000)
  await expect(page.locator('body')).not.toContainText(s.file.file_name)
  expect(s.reads).toHaveLength(reads)
  expect(s.writes).toHaveLength(1)
})

test('没有任何失败行仍可按明确建议重扫中断原件', async ({ page }) => {
  const s = await scenario(page)
  s.file = {
    ...s.file,
    scan_complete: false,
    total_rows: 98,
    failed_rows: 0,
    recommended_action: 'RESCAN',
  }
  s.tasks[0] = {
    ...s.tasks[0]!,
    scan_complete: false,
    total_rows: null,
    processed_rows: 98,
    failed_rows: 0,
    progress_percent: null,
  }
  await openFile(page)
  await confirm(page)
  await expect(page.getByRole('dialog')).toContainText(/重新扫描|扫描完整文件/)
  expect(s.writes).toHaveLength(0)
})
