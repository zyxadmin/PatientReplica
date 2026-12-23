import type { Page, Request, Route } from '@playwright/test'
import { test, expect, success, institution, prefix } from './ods-api'
import { failure, checkStorage } from './auth-api'
import { exampleId, mockRead } from '../../src/api/ods/sample'
import type { Schema } from '../../src/api/ods/validate'
const files = ['same.xlsx', 'empty.xlsx', 'new.xlsx'].map((name, i) => ({
  name,
  mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  buffer: Buffer.from([0, 9, 128, 255, i]),
}))
const duplicate = {
  index: 0,
  result: 'DUPLICATE',
  existing_batch_id: exampleId,
  existing_file_id: '31',
} satisfies Schema['DuplicateFile']
const rejected = {
  index: 1,
  result: 'REJECTED',
  reason_code: 'EMPTY_FILE',
} satisfies Schema['RejectedFile']
const receipt: Schema['UploadReceipt'] = {
  batch_id: '24',
  batch_no: 'B20261218-0012',
  accepted_count: 1,
  rejected_count: 1,
  duplicate_count: 1,
  files: [duplicate, rejected, { index: 2, result: 'ACCEPTED', file_id: '35', task_id: '65' }],
}
const envelope = { message: 'private-server-detail', data: null, request_id: 'upload_01' }
function button(page: Page, name: string) {
  return page.getByRole('button', { name, exact: true })
}
async function prepare(
  page: Page,
  respond: (route: Route, attempt: number) => Promise<void>,
  count = 2,
) {
  const writes: Request[] = []
  await page.route('**/api/v1/ods/import-batches', async (route) => {
    const req = route.request()
    if (req.method() !== 'POST') return route.fallback()
    writes.push(req)
    expect(req.url()).toBe('http://127.0.0.1:5178' + prefix + '/import-batches')
    expect(req.headers()['x-csrf-token']).toBe('test-only-token-1')
    expect(req.headers()['idempotency-key']).toMatch(/^[!-~]{1,64}$/)
    await respond(route, writes.length)
  })
  await page.goto('/ods')
  await expect(button(page, '十二月随访汇总')).toBeVisible()
  const queries: URL[] = []
  await page.route('**/api/v1/ods/institution-options?*', async (route) => {
    queries.push(new URL(route.request().url()))
    await success(route, { items: [institution], page: 1, page_size: 20, total: 1 })
  })
  await expect(button(page, '新建导入批次')).toBeVisible()
  await button(page, '新建导入批次').click()
  const dialog = page.getByRole('dialog', { name: '新建导入批次' })
  await dialog.getByRole('combobox', { name: '医疗机构' }).click()
  await page.getByRole('option', { name: institution.institution_name }).click()
  expect(queries.length).toBeGreaterThan(0)
  for (const q of queries)
    expect(Object.fromEntries(q.searchParams)).toEqual({
      purpose: 'upload',
      page: '1',
      page_size: '20',
    })
  await dialog.locator('input[type=file]').setInputFiles(files.slice(0, count))
  return { writes, dialog, submit: button(page, '提交导入') }
}
async function multipart(req: Request) {
  const type = req.headers()['content-type']!
  expect(type).toMatch(/^multipart\/form-data;\s*boundary=.+/)
  return new Response(new Uint8Array(req.postDataBuffer()!), {
    headers: { 'Content-Type': type },
  }).formData()
}
test('I8 新文件选择器和提示只允许 .xlsx，大小写不敏感', async ({ page }) => {
  const { writes, dialog, submit } = await prepare(
    page,
    (r) =>
      success(
        r,
        {
          ...receipt,
          duplicate_count: 0,
          rejected_count: 0,
          files: [{ index: 0, result: 'ACCEPTED', file_id: '35', task_id: '65' }],
        } satisfies Schema['UploadReceipt'],
        202,
      ),
    0,
  )
  const picker = dialog.locator('input[type=file]')
  await expect.soft(picker).toHaveAttribute('accept', '.xlsx')
  await expect.soft(dialog).toContainText('仅限 .xlsx')
  await picker.setInputFiles({ ...files[0]!, name: 'uppercase.XLSX' })
  await submit.click()
  await expect(page.getByRole('dialog', { name: '导入受理结果' })).toContainText(receipt.batch_no)
  expect(writes).toHaveLength(1)
  const part = (await multipart(writes[0]!)).get('files')
  if (!part || typeof part === 'string') throw Error('缺少文件')
  expect(part.name).toBe('uppercase.XLSX')
})
test('I8 旧后缀不能绕过选择器，混选时不发请求，移除后只提交剩余文件', async ({ page }) => {
  const { writes, dialog, submit } = await prepare(
    page,
    (r) => failure(r, 422, 'COMMON_VALIDATION_ERROR'),
    1,
  )
  const picker = dialog.locator('input[type=file]')
  for (const name of ['old.xls', 'old.XLS', 'bad.xlsx.xls']) {
    await picker.setInputFiles({ ...files[0]!, name })
    await submit.click()
    await expect(dialog.getByRole('alert')).toContainText('.xlsx')
    expect(writes).toHaveLength(0)
    await dialog
      .getByRole('row')
      .filter({ hasText: name })
      .getByRole('button', { name: '移除' })
      .click()
  }
  await submit.click()
  await expect(dialog.getByRole('alert')).toContainText('参数')
  expect(writes).toHaveLength(1)
  const parts = (await multipart(writes[0]!)).getAll('files')
  expect(parts.map((p) => (typeof p === 'string' ? null : p.name))).toEqual(['same.xlsx'])
})
test('多份真实 File 按序传输，防重提交，202 逐文件确认，受理与完成分开', async ({ page }) => {
  let release!: () => void
  const wait = new Promise<void>((resolve) => {
    release = resolve
  })
  const { writes, dialog, submit } = await prepare(
    page,
    async (r) => {
      await wait
      await success(r, receipt, 202)
    },
    3,
  )
  await dialog.getByLabel('批次名称').fill('模拟三份')
  await dialog.getByLabel('数据起日').fill('2026-12-15')
  await dialog.getByLabel('数据止日').fill('2026-12-01')
  await submit.click()
  await expect(dialog.getByRole('alert')).toContainText('起日')
  expect(writes).toHaveLength(0)
  await dialog.getByLabel('数据止日').fill('2026-12-18')
  await submit.click()
  try {
    await expect(submit).toBeDisabled()
    await expect.poll(() => writes.length).toBe(1)
    const data = await multipart(writes[0]!)
    expect(data.get('institution_id')).toBe('101')
    expect(data.get('batch_name')).toBe('模拟三份')
    expect(data.get('data_start_date')).toBe('2026-12-15')
    expect(data.get('data_end_date')).toBe('2026-12-18')
    expect(data.has('remark')).toBe(false)
    const parts = data.getAll('files')
    expect(parts).toHaveLength(3)
    for (const [i, part] of parts.entries()) {
      if (typeof part === 'string') throw Error('文件被序列化成文本')
      expect(part.name).toBe(files[i]!.name)
      expect(Buffer.from(await part.arrayBuffer())).toEqual(files[i]!.buffer)
    }
  } finally {
    release()
  }
  await expect(page.getByRole('dialog')).toContainText(receipt.batch_no)
  for (const [name, status] of [
    ['same.xlsx', '重复'],
    ['empty.xlsx', '拒绝'],
    ['new.xlsx', '已受理'],
  ] as const) {
    const row = page.getByRole('dialog').getByRole('row').filter({ hasText: name })
    await expect(row).toContainText(status)
  }
  await expect(page.getByRole('dialog')).toContainText('31')
  await expect(page.getByRole('dialog')).toContainText('65')
  await expect(page.getByRole('dialog')).not.toContainText('导入成功')
  const running = mockRead(new URL(prefix + '/import-tasks/63', page.url()))
  if (!('task_type' in running)) throw Error('缺少进度样例')
  let queries = 0
  await page.route('**' + prefix + '/import-tasks/65', async (r) => {
    expect(r.request().method()).toBe('GET')
    queries++
    await success(r, {
      ...running,
      id: '65',
      file_id: '35',
      current_sheet_name: '新增明细',
    } satisfies Schema['ImportTask'])
  })
  await page
    .getByRole('dialog')
    .getByRole('row')
    .filter({ hasText: 'new.xlsx' })
    .getByRole('button', { name: /进度/ })
    .click()
  await expect.poll(() => queries).toBeGreaterThan(0)
  await expect(page.getByRole('dialog').filter({ hasText: '新增明细' })).toContainText('处理中')
  expect(writes).toHaveLength(1)
  await checkStorage(page, 'same.xlsx', '模拟三份', writes[0]!.headers()['idempotency-key']!)
})
const errors = [
  {
    status: 409,
    body: {
      ...envelope,
      code: 'ODS_FILE_DUPLICATE',
      files: [duplicate, { ...duplicate, index: 1, existing_file_id: '32' }],
    },
    expected: ['重复', '重复'],
  },
  {
    status: 422,
    body: { ...envelope, code: 'ODS_INVALID_FILE', files: [duplicate, rejected] },
    expected: ['重复', '拒绝'],
  },
  {
    status: 422,
    body: { ...envelope, code: 'ODS_INVALID_FILE', files: [{ ...rejected, index: 0 }, rejected] },
    expected: ['拒绝', '拒绝'],
  },
] satisfies Array<{
  status: number
  body: Schema['UploadConflict'] | Schema['UploadInvalid']
  expected: string[]
}>
for (const row of errors)
  test(
    '零受理 ' + row.status + ' ' + row.expected.join('、') + ' 保留逐文件结果',
    async ({ page }) => {
      const { writes, submit } = await prepare(page, (r) =>
        r.fulfill({ status: row.status, json: row.body }),
      )
      await submit.click()
      for (const [i, status] of row.expected.entries())
        await expect(
          page.getByRole('dialog').getByRole('row').filter({ hasText: files[i]!.name }),
        ).toContainText(status)
      await expect(page.getByRole('dialog')).not.toContainText('private-server-detail')
      await expect(page.getByRole('dialog')).not.toContainText('已受理')
      expect(writes).toHaveLength(1)
      const form = await multipart(writes[0]!)
      expect([...form.keys()].sort()).toEqual(['files', 'files', 'institution_id'])
    },
  )
for (const [status, code, label] of [
  [409, 'ODS_IDEMPOTENCY_CONFLICT', '冲突'],
  [422, 'COMMON_VALIDATION_ERROR', '参数'],
  [413, 'TOO_LARGE', '限制'],
  [503, 'ODS_NOT_READY', '未就绪'],
  [403, 'AUTH_FORBIDDEN', '权限'],
] as const) {
  test('上传无逐项结果 ' + status + ' 显示安全原因，保留草稿', async ({ page }) => {
    const { writes, submit, dialog } = await prepare(page, (r) => failure(r, status, code))
    await dialog.getByLabel('批次名称').fill('保留草稿')
    await submit.click()
    await expect(dialog.getByRole('alert')).toContainText(label)
    if (code === 'ODS_NOT_READY') await expect(dialog.getByRole('alert')).not.toContainText('核实')
    await expect(dialog.getByRole('alert')).toContainText('failed_01')
    await expect(dialog).not.toContainText('private-server-detail')
    await expect(dialog).not.toContainText('已受理')
    await expect(page.locator('body')).not.toContainText(/导入成功|提交成功|private-server-detail/)
    await expect(dialog.getByLabel('批次名称')).toHaveValue('保留草稿')
    expect(writes).toHaveLength(1)
  })
}
test('上传返回 401 退出受保护页面，清除文件和草稿，不重发', async ({ page, api }) => {
  const { writes, submit, dialog } = await prepare(page, (r) => {
    api.signedIn = false
    return failure(r, 401, 'AUTH_UNAUTHORIZED')
  })
  await dialog.getByLabel('批次名称').fill('旧会话草稿')
  await submit.click()
  await expect(page).toHaveURL(/\/login$/)
  await expect(page.getByRole('heading', { name: '欢迎登录' })).toBeVisible()
  await expect(page.getByRole('navigation')).toHaveCount(0)
  await expect(dialog).toHaveCount(0)
  await expect(page.locator('input[type=file]')).toHaveCount(0)
  await expect(page.locator('body')).not.toContainText(
    /旧会话草稿|same\.xlsx|private-server-detail|已受理/,
  )
  await checkStorage(
    page,
    '旧会话草稿',
    'same.xlsx',
    'empty.xlsx',
    writes[0]!.headers()['idempotency-key']!,
  )
  expect(writes).toHaveLength(1)
})
async function payload(req: Request) {
  const form = await multipart(req)
  return Promise.all(
    [...form.entries()].map(async ([field, value]) => [
      field,
      typeof value === 'string'
        ? value
        : {
            name: value.name,
            mimeType: value.type,
            buffer: Buffer.from(await value.arrayBuffer()),
          },
    ]),
  )
}
test('超时与 503 结果未知不自动重发，原样重放复用键，仍未知时修改内容换键', async ({ page }) => {
  const { writes, submit, dialog } = await prepare(page, (r, n) =>
    n === 1
      ? r.abort('timedout')
      : n === 2
        ? failure(r, 503, 'ODS_UNAVAILABLE')
        : failure(r, 422, 'COMMON_VALIDATION_ERROR'),
  )
  await dialog.getByLabel('批次名称').fill('重放样例')
  await submit.click()
  await expect(dialog.getByRole('alert')).toContainText('核实')
  expect(writes).toHaveLength(1)
  await submit.click()
  const alert = dialog.getByRole('alert')
  await expect(alert).toContainText('failed_01')
  await expect(alert).toContainText('核实')
  await expect(alert).not.toContainText(/未就绪|private-server-detail/)
  expect(writes).toHaveLength(2)
  const original = await payload(writes[0]!)
  expect(original).toHaveLength(4)
  expect(original).toEqual(
    expect.arrayContaining([
      ['institution_id', '101'],
      ['batch_name', '重放样例'],
    ]),
  )
  expect(original.filter(([field]) => field === 'files')).toEqual(
    files.slice(0, 2).map((file) => ['files', file]),
  )
  expect(await payload(writes[1]!)).toEqual(original)
  await dialog.getByLabel('备注').fill('改动')
  await submit.click()
  await expect(alert).toContainText('参数')
  expect(writes).toHaveLength(3)
  const keys = writes.map((r) => r.headers()['idempotency-key'])
  expect(keys[0]).toBe(keys[1])
  expect(keys[2]).not.toBe(keys[0])
  expect((await multipart(writes[2]!)).get('remark')).toBe('改动')
})
test('非法受理回执不显示成功或原文', async ({ page }) => {
  const { submit, dialog } = await prepare(
    page,
    (r) =>
      success(
        r,
        { ...receipt, files: [duplicate, rejected, { ...receipt.files[2], index: 0 }] },
        202,
      ),
    3,
  )
  await submit.click()
  await expect(dialog.getByRole('alert')).toContainText('核实')
  await expect(dialog).not.toContainText(receipt.batch_no)
})

test('首次导入从受理回执跟踪至完成，回到概览看到新增成功行', async ({ page }) => {
  await page.clock.install()
  const first = mockRead(new URL(prefix + '/import-tasks/61', 'http://127.0.0.1:5178'))
  const base = mockRead(new URL(prefix + '/summary', 'http://127.0.0.1:5178'))
  const file = mockRead(new URL(prefix + '/files/31', 'http://127.0.0.1:5178'))
  if (!('task_type' in first) || !('batch_count' in base) || !('file_hash' in file))
    throw Error('缺少模板')
  const single = {
    ...receipt,
    duplicate_count: 0,
    rejected_count: 0,
    files: [{ index: 0, result: 'ACCEPTED', file_id: '35', task_id: '65' }],
  } satisfies Schema['UploadReceipt']
  const { writes, submit } = await prepare(page, (r) => success(r, single, 202), 1)
  let complete = false
  const task = (): Schema['ImportTask'] => ({
    ...first,
    id: '65',
    file_id: '35',
    status: complete ? 2 : 1,
    success_rows: complete ? 8 : 3,
    failed_rows: 0,
    processed_rows: complete ? 8 : 3,
    total_rows: complete ? 8 : null,
    progress_percent: complete ? 100 : null,
    scan_complete: complete,
    finished_at: complete ? first.finished_at : null,
  })
  await page.route('**/ods/import-tasks/65', (r) => success(r, task()))
  await page.route('**/ods/files/35/tasks?*', (r) =>
    success(r, { page: 1, page_size: 20, total: 1, items: [task()] }),
  )
  await page.route('**/ods/files/35', (r) =>
    success(r, {
      ...file,
      file_name: 'same.xlsx',
      id: '35',
      batch_id: '24',
      latest_task_id: '65',
      recommended_action: null,
      action_block_reason: complete ? 'NO_ACTION' : 'ACTIVE_TASK',
      status: task().status,
      scan_complete: complete,
      total_rows: task().processed_rows,
      success_rows: task().success_rows,
      failed_rows: 0,
    } satisfies Schema['FileDetail']),
  )
  await page.route('**/ods/summary', (r) =>
    success(r, {
      ...base,
      batch_count: 4,
      file_count: 5,
      success_rows: complete ? 346 : 341,
      total_rows: complete ? 348 : 343,
      running_task_count: complete ? 1 : 2,
    }),
  )
  await submit.click()
  const d = page.getByRole('dialog')
  await expect(d).toContainText('已受理')
  await expect(d).not.toContainText('导入成功')
  await d.getByRole('button', { name: '查看进度' }).click()
  await expect(d).toContainText(/已处理\s*3/)
  await expect(d).not.toContainText('%')
  complete = true
  await page.clock.fastForward(10000)
  await expect(d).toContainText(/成功\s*8/)
  await d.getByRole('button', { name: '返回受理结果' }).click()
  await d.getByRole('button', { name: '关闭', exact: true }).last().click()
  await expect(page.getByLabel('有效数据概览')).toContainText(/成功导入\s*346/)
  expect(writes).toHaveLength(1)
})
