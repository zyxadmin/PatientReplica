import { test, expect } from '../e2e/ods-api'
import { checkStorage } from '../e2e/auth-api'
import { history } from '../e2e/ods-fourth'
import {
  empty,
  batchPath,
  filesPath,
  filePath,
  begin,
  button,
  checkWrite,
  confirm,
  finish,
  first,
  initial,
  label,
  open,
  other,
  prefix,
  reason,
  scenario,
  success,
  hasReads,
  marked,
  uploadPath,
} from './cases'

for (const scope of ['file', 'batch'] as const) {
  test(scope + ' 两步确认、返回修改、取消、锁定、精确传输和结果', async ({ page, api }) => {
    const s = await scenario(page)
    const messages: string[] = []
    page.on('console', (m) => messages.push(m.text()))
    let release!: () => void
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    s.post = async (r) => {
      await gate
      await success(r, finish(s, scope))
    }
    await open(page, scope)
    const { input, next, dialog } = await begin(page, scope)
    await input.fill('临时输入')
    await next.click()
    const back = dialog.getByRole('button', { name: /上一步|返回修改/ })
    await back.click()
    await expect(input).toHaveValue('临时输入')
    await dialog.getByRole('button', { name: '取消' }).click()
    await expect(dialog).toBeHidden()
    await button(page, label[scope]).click()
    await expect(input).toHaveValue('')
    await input.fill('　' + reason + '  ')
    await next.click()
    await expect(dialog).toContainText(scope === 'file' ? first.file_name : initial.batch_no)
    await expect(dialog).toContainText(
      scope === 'file' ? /仅.*文件|当前文件|这份文件/ : /2\s*份|2\s*个/,
    )
    if (scope === 'batch') {
      await expect(dialog).toContainText(initial.institution_name)
      await expect(dialog).toContainText(initial.batch_name!)
    }
    await expect(dialog).toContainText(/保留.*历史|历史.*保留|历史.*可查/)
    await expect(dialog).toContainText(/不再计入|移出.*统计|退出.*统计|从.*统计.*移除/)
    await expect(dialog).toContainText(/不可撤销|不能撤销|无法撤销/)
    await expect.poll(async () => (await dialog.innerText()).includes(reason)).toBe(true)
    expect(s.writes).toHaveLength(0)
    const send = dialog.getByRole('button', {
      name: scope === 'file' ? '确认作废文件' : '确认整批作废',
      exact: true,
    })
    const before = s.reads.length
    try {
      await send.evaluate((el) => {
        if (!(el instanceof HTMLButtonElement)) throw Error()
        el.click()
        el.click()
      })
      await expect.poll(() => s.writes.length).toBe(1)
      await expect(send).toBeDisabled()
      await page.keyboard.press('Escape')
      await expect(dialog).toBeVisible()
      await expect(page.locator('body')).not.toContainText(/作废成功|已全部作废/)
      checkWrite(s.writes[0]!, scope, api.identity.csrf_token)
      await hasReads(s, before, ...(scope === 'file' ? [filePath] : [batchPath, filesPath]))
    } finally {
      release()
    }
    await expect(dialog).toBeHidden()
    await expect(button(page, label[scope])).toBeDisabled()
    await expect(page.locator('main')).toContainText(scope === 'file' ? '已作废' : '全部作废')
    await checkStorage(page, reason, api.identity.csrf_token)
    expect(messages.some((m) => m.includes(reason))).toBe(false)
    expect(s.writes.length).toBe(1)
  })
}

test('空白不可提交，按字符检查边界，不静默截断原因', async ({ page, api }) => {
  const s = await scenario(page)
  const value = '样'.repeat(254) + '🍀'
  s.post = (r) => {
    finish(s, 'file')
    s.files[0] = marked(first, value)
    return success(r, s.files[0])
  }
  await open(page, 'file')
  const { input, next, dialog } = await begin(page, 'file')
  for (const invalid of ['', ' 　\n', '字'.repeat(256)]) {
    await input.fill(invalid)
    await expect(next).toBeDisabled()
    await expect(input).toHaveValue(invalid)
  }
  await expect(dialog).toContainText('255')
  await input.fill('一')
  await expect(next).toBeEnabled()
  await input.fill(' ' + value + '　')
  await next.click()
  await dialog.getByRole('button', { name: '确认作废文件' }).click()
  await expect.poll(() => s.writes.length).toBe(1)
  checkWrite(s.writes[0]!, 'file', api.identity.csrf_token, value)
})

test('单文件作废退出有效统计，仍能查任务、异常、字典和原行，保留批次筛选', async ({ page }) => {
  const s = await scenario(page)
  let after = -1
  s.post = async (r) => {
    after = s.reads.length
    await success(r, finish(s, 'file'))
  }
  await page.goto('/ods')
  const metrics = page.getByLabel('有效数据概览')
  await expect(metrics).toContainText('338')
  await page.getByLabel('批次名称').fill('随访')
  await button(page, '查询').click()
  await expect(button(page, '门诊记录增量')).toHaveCount(0)
  await button(page, initial.batch_name!).click()
  await button(page, '文件详情').first().click()
  await expect(button(page, '重新导入')).toBeEnabled()
  await (await confirm(page, 'file')).click()
  const main = page.locator('main')
  await expect(main).toContainText('模拟处置员')
  await expect(main).toContainText('11:14:15')
  await expect.poll(async () => (await main.innerText()).includes(reason)).toBe(true)
  await expect(page.locator('main header:visible')).toContainText('部分成功')
  await expect(main).toContainText(/历史.*结果|历史.*统计|不计入.*统计|不再计入/)
  await expect(button(page, '重新导入')).toBeDisabled()
  await expect(button(page, '作废文件')).toBeDisabled()
  expect(after).toBeGreaterThanOrEqual(0)
  await hasReads(
    s,
    after,
    prefix + '/summary',
    uploadPath,
    filePath,
    filePath + '/tasks',
    filePath + '/sheets',
  )
  await expect(history(page)).toContainText('首次导入')
  await expect(history(page)).toContainText(/成功\s*98.*失败\s*2/)
  await button(page, '导入异常').click()
  const issues = page.getByLabel('导入异常列表', { exact: true })
  await expect(issues.getByRole('row').filter({ hasText: '第 28 行' })).toContainText('未解决')
  await button(page, '字段字典').click()
  await expect(page.getByRole('columnheader', { name: '字典行号' })).toBeVisible()
  await button(page, '原始数据').click()
  await button(page, '浏览').first().click()
  await expect(page.getByLabel('原始记录', { exact: true })).toContainText('0000103')
  await button(page, '返回批次详情').click()
  const files = page.getByLabel('批次文件列表', { exact: true })
  await expect(files.getByRole('row').filter({ hasText: first.file_name })).toContainText('已作废')
  await expect(files.getByRole('row').filter({ hasText: other.file_name })).not.toContainText(
    '已作废',
  )
  await expect(main).toContainText(/有效文件\s*1 份/)
  await button(page, '返回导入批次').click()
  await expect(metrics).toContainText(/成功导入\s*240/)
  await expect(metrics).toContainText(/未解决失败行\s*0/)
  await expect(page.getByLabel('批次名称')).toHaveValue('随访')
  await expect(
    page
      .getByLabel('导入批次列表', { exact: true })
      .getByRole('row')
      .filter({ hasText: initial.batch_no })
      .locator('td.num'),
  ).toHaveText(['1', '80', '0'])
  expect(s.writes.length).toBe(1)
})

test('批内已有作废记录，确认只含剩余有效目标，读回旧处置记录及状态 6', async ({ page }) => {
  const s = await scenario(page)
  s.files = [
    { ...marked(first, '较早记录'), voided_at: '2026-12-18T00:00:00Z', voided_by: '原操作员' },
    other,
  ]
  s.batch = {
    ...initial,
    file_count: 1,
    status: 2,
    total_rows: 80,
    success_rows: 80,
    failed_rows: 0,
  }
  let after = -1
  s.post = async (r) => {
    after = s.reads.length
    await success(r, finish(s, 'batch'))
  }
  await open(page, 'batch')
  const send = await confirm(page, 'batch')
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText(/1\s*(份|个)/)
  await expect(dialog).toContainText(/已作废.*(保留|不变|不受影响|不包含|不重复)|不含.*已作废/)
  const expand = dialog.getByRole('button', { name: /清单|展开|查看文件/ })
  if (await expand.isVisible()) await expand.click()
  await expect(dialog).toContainText(other.file_name)
  await send.click()
  await expect(page.locator('main header:visible')).toContainText('全部作废')
  await expect(page.locator('main')).toContainText(/有效文件\s*0 份/)
  await expect(button(page, '整批作废')).toBeDisabled()
  expect(after).toBeGreaterThanOrEqual(0)
  await hasReads(s, after, batchPath, filesPath, prefix + '/summary')
  const rows = page.getByLabel('批次文件列表', { exact: true }).locator('tbody tr')
  await expect(rows.filter({ hasText: '已作废' })).toHaveCount(2)
  await rows.first().getByRole('button', { name: '文件详情' }).click()
  await expect(page.locator('main')).toContainText('原操作员')
  await expect(page.locator('main')).toContainText('较早记录')
  await expect(button(page, '重新导入')).toBeDisabled()
  await button(page, '返回批次详情').click()
  await button(page, '返回导入批次').click()
  await expect(page.getByLabel('有效数据概览')).toContainText(/成功导入\s*160/)
  expect(s.writes.length).toBe(1)
})
test('在同一会话作废后用新键发送同一机构的相同文件', async ({ page }) => {
  const s = await scenario(page)
  s.files = [first]
  s.batch = { ...initial, file_count: 1, total_rows: 100, success_rows: 98 }
  const keys: string[] = []
  const bytes = Buffer.from([0, 3, 7, 13, 255])
  s.post = async (r) => {
    const req = r.request()
    if (new URL(req.url()).pathname === uploadPath) {
      const form = await new Response(new Uint8Array(req.postDataBuffer()!), {
        headers: { 'Content-Type': req.headers()['content-type']! },
      }).formData()
      expect(form.get('institution_id')).toBe(first.institution_id)
      const part = form.get('files')
      if (!part || typeof part === 'string') throw Error('未找到上传文件')
      expect(Buffer.from(await part.arrayBuffer())).toEqual(bytes)
      const key = req.headers()['idempotency-key']
      if (!key) throw Error('未发送上传幂等键')
      keys.push(key)
      const old = keys.length === 1
      return success(
        r,
        {
          batch_id: old ? initial.id : '24',
          batch_no: old ? initial.batch_no : 'B20261221-0004',
          accepted_count: 1,
          rejected_count: 0,
          duplicate_count: 0,
          files: [
            {
              index: 0,
              result: 'ACCEPTED',
              file_id: old ? '31' : '35',
              task_id: old ? '61' : '65',
            },
          ],
        },
        202,
      )
    }
    expect(req.url()).toBe('http://127.0.0.1:5178' + filePath + '/void')
    s.files = [marked(first)]
    s.batch = empty
    return success(r, s.files[0])
  }
  async function upload() {
    await button(page, '新建导入批次').click()
    const dialog = page.getByRole('dialog')
    await dialog.getByRole('combobox', { name: '医疗机构' }).click()
    await page.getByRole('option', { name: initial.institution_name }).click()
    await dialog.locator('input[type=file]').setInputFiles({
      name: first.file_name,
      mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      buffer: bytes,
    })
    await button(page, '提交导入').click()
    await expect(dialog).toContainText('已受理')
  }
  await page.goto('/ods')
  await upload()
  await button(page, '查看批次').click()
  await button(page, '文件详情').click()
  await (await confirm(page, 'file')).click()
  await expect(page.locator('main header:visible')).toContainText('已作废')
  await button(page, '返回批次详情').click()
  await button(page, '返回导入批次').click()
  await upload()
  await expect(page.getByRole('dialog')).toContainText('65')
  expect(new Set(keys).size).toBe(2)
  expect(s.writes.length).toBe(3)
})
for (const scope of ['file', 'batch'] as const) {
  test('S7 作废开关开启时仅概况不能作废 ' + scope, async ({ page }) => {
    const s = await scenario(page)
    await page.route('**/api/v1/admin-users/me/permissions', (r) =>
      success(r, { is_admin: false, permissions: ['ods.view'] }),
    )
    s.batch.batch_name = null
    for (const f of s.files) f.file_name = '文件 ' + f.id + '.xlsx'
    await page.goto('/ods?batch=' + initial.id + (scope === 'file' ? '&file=31' : ''))
    await expect(
      page.getByLabel(scope === 'file' ? '导入任务列表' : '批次文件列表', { exact: true }),
    ).toBeVisible()
    await expect(button(page, label[scope])).toHaveCount(0)
    expect(s.writes).toHaveLength(0)
  })
  test('S7 仅概况与作废，允许脱敏回执且不读取原始记录 ' + scope, async ({ page, api }) => {
    const s = await scenario(page)
    const raw: string[] = []
    page.on('request', (r) => {
      const u = new URL(r.url())
      if (
        u.searchParams.has('batch_name') ||
        /\/api\/v1\/ods\/(sheets\/|files\/\d+\/field-dictionary)/.test(u.pathname) ||
        'x-ods-patient-no' in r.headers()
      )
        raw.push(u.pathname)
    })
    await page.route('**/api/v1/admin-users/me/permissions', (r) =>
      success(r, { is_admin: false, permissions: ['ods.view', 'ods.void'] }),
    )
    s.batch.batch_name = null
    for (const f of s.files) f.file_name = '文件 ' + f.id + '.xlsx'
    s.post = async (r) => {
      finish(s, scope)
      s.files = s.files.map((f) => ({ ...f }))
      for (const f of s.files) {
        f.file_name = '文件 ' + f.id + '.xlsx'
        f.void_reason = null
      }
      s.batch = { ...s.batch, batch_name: null }
      await success(r, scope === 'file' ? s.files[0] : s.batch)
    }
    await page.goto('/ods?batch=' + initial.id + (scope === 'file' ? '&file=31' : ''))
    await expect(button(page, label[scope])).toBeEnabled()
    await expect(button(page, '重新导入')).toHaveCount(0)
    await (await confirm(page, scope)).click()
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await expect(
      page
        .getByRole('status')
        .filter({ hasText: scope === 'file' ? '文件已作废' : '本批有效文件已全部作废' }),
    ).toBeVisible()
    await expect(page.locator('main')).not.toContainText(/待核对|无法确认|提交结果未知/)
    expect(s.writes).toHaveLength(1)
    checkWrite(s.writes[0]!, scope, api.identity.csrf_token)
    expect(raw).toEqual([])
  })
}
