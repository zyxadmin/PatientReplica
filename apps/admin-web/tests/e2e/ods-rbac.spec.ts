import type { Page } from '@playwright/test'
import { test, expect, prefix, success, institution } from './ods-api'
import { checkStorage, failure } from './auth-api'
import {
  fileURL,
  filePath,
  button,
  confirm,
  scenario,
  parentId,
  activate,
  pending,
} from './ods-fourth'
import { mockRead } from '../../src/api/ods/sample'

function mask(v: unknown): unknown {
  if (!v || typeof v !== 'object') return v
  if ('items' in v && Array.isArray(v.items)) return { ...v, items: v.items.map(mask) }
  if ('batch_no' in v) return { ...v, batch_name: null, remark: null }
  if ('file_name' in v && 'id' in v)
    return { ...v, file_name: '文件 ' + v.id + '.xlsx', void_reason: null, patient_trace: null }
  if ('sheet_no' in v)
    return {
      ...v,
      headers: null,
      header_merges: null,
      sheet_name: '工作表 ' + v.sheet_no,
      data_domain: null,
    }
  if ('error_message' in v)
    return { ...v, sheet_name: null, error_message: '请根据错误码核查导入情况' }
  if ('current_sheet_name' in v) return { ...v, current_sheet_name: null }
  return v
}
async function grants(page: Page, ...leaves: string[]) {
  const state = { leaves, checks: 0, forbidden: [] as string[], reads: [] as URL[] }
  await page.route('**/api/v1/admin-users/me/permissions', (r) => {
    state.checks++
    return success(r, { is_admin: false, permissions: state.leaves.map((x) => 'ods.' + x).sort() })
  })
  page.on('request', (req) => {
    const url = new URL(req.url())
    if (!url.pathname.startsWith('/api/v1/')) return
    if (
      url.pathname.startsWith('/api/v1/medical-institutions') ||
      (!state.leaves.includes('view_records') &&
        (url.searchParams.has('batch_name') ||
          'x-ods-patient-no' in req.headers() ||
          /\/sheets\/|\/field-dictionary/.test(url.pathname)))
    )
      state.forbidden.push(url.pathname)
    if (url.pathname.startsWith(prefix) && req.method() === 'GET') state.reads.push(url)
  })
  await page.route('**/api/v1/ods/**', (r) => {
    const url = new URL(r.request().url())
    if (
      r.request().method() !== 'GET' ||
      state.leaves.includes('view_records') ||
      url.pathname.endsWith('institution-options')
    )
      return r.fallback()
    return success(r, mask(mockRead(url)))
  })
  return state
}
const rawButtons = /^(原始数据|患者追溯|字段字典|查看字典|浏览|定位原行|查看工作表)$/
test('S6 仅概况首页与筛选、批次、文件、任务、异常只走授权读取', async ({ page }, info) => {
  const s = await grants(page, 'view')
  await page.goto('/')
  await expect(page).toHaveURL('/ods')
  await expect(page.getByRole('link', { name: /医疗机构|操作日志|管理员管理/ })).toHaveCount(0)
  await expect(button(page, '新建导入批次')).toHaveCount(0)
  await expect(page.getByLabel('批次名称')).toHaveCount(0)
  const batch = button(page, 'B20261218-0001')
  await expect(batch).toBeVisible()
  await page.getByLabel('批次号').fill('B20261218')
  await button(page, '查询').click()
  await expect
    .poll(() => s.reads.some((x) => x.searchParams.get('batch_no') === 'B20261218'))
    .toBe(true)
  expect(
    s.reads.some(
      (x) =>
        x.pathname === prefix + '/institution-options' &&
        x.searchParams.get('purpose') === 'filter',
    ),
  ).toBe(true)
  await batch.click()
  await expect(button(page, '文件详情').first()).toBeVisible()
  await expect(page.getByRole('button', { name: rawButtons })).toHaveCount(0)
  await expect(button(page, '整批作废')).toHaveCount(0)
  await button(page, '文件详情').first().click()
  await expect(page.getByRole('heading', { name: '文件 31.xlsx' })).toBeVisible()
  await expect(page.getByLabel('工作表列表', { exact: true })).toContainText('工作表 1')
  await expect(page.getByRole('button', { name: rawButtons })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /作废文件|重新导入/ })).toHaveCount(0)
  await page.screenshot({ path: info.outputPath('overview-only.png'), fullPage: true })
  await expect(page.getByLabel('导入任务列表', { exact: true })).toBeVisible()
  await button(page, '导入异常').click()
  await button(page, '详情').first().click()
  await expect(page.getByRole('dialog')).toContainText('请根据错误码核查导入情况')
  await expect(page.getByRole('button', { name: rawButtons })).toHaveCount(0)
  expect(s.forbidden).toEqual([])
})
for (const view of ['raw', 'dictionary', 'patient']) {
  test('S6 概况直输受限视图 ' + view, async ({ page }) => {
    const s = await grants(page, 'view')
    await page.goto(fileURL + '&view=' + view + '&sheet=41&row=3&col=2')
    await expect(page.getByRole('heading', { name: '文件 31.xlsx' })).toBeVisible()
    await expect(page.getByLabel('工作表列表', { exact: true })).toBeVisible()
    await expect(page.getByRole('button', { name: rawButtons })).toHaveCount(0)
    expect(s.forbidden).toEqual([])
  })
}
test('S6 续页被拒，仅撤销原始读取，清掉游标、原文和筛选，仅保留概况', async ({ page }) => {
  const s = await grants(page, 'view', 'view_records')
  await page.goto('/ods')
  await expect(button(page, '十二月随访汇总')).toBeVisible()
  await page.getByLabel('批次名称').fill('随访')
  await button(page, '查询').click()
  await button(page, '十二月随访汇总').click()
  await button(page, '文件详情').first().click()
  await button(page, '原始数据').click()
  await button(page, '浏览').first().click()
  const grid = page.getByLabel('原始记录', { exact: true })
  await expect(grid).toContainText('0000103')
  const before = s.checks
  let denials = 0
  await page.route('**/sheets/41/records?*', (r) => {
    denials++
    expect(new URL(r.request().url()).searchParams.get('cursor')).toBe('sample-23')
    s.leaves = ['view']
    return failure(r, 403, 'AUTH_FORBIDDEN')
  })
  await button(page, '下一页').click()
  await expect(page.getByRole('heading', { name: '文件 31.xlsx' })).toBeVisible()
  await expect(page.getByLabel('工作表列表', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: rawButtons })).toHaveCount(0)
  await expect(page.locator('body')).not.toContainText(/0000103|随访记录_12|十二月随访汇总/)
  await expect(page.getByLabel('批次名称')).toHaveCount(0)
  expect([denials, s.checks - before]).toEqual([1, 1])
  expect(s.forbidden).toEqual([])
  await checkStorage(page, 'sample-23', '0000103', '随访')
})
test('S7 仅上传和概况，无机构管理权，上传后不读取原始记录', async ({ page }, info) => {
  const s = await grants(page, 'view', 'upload')
  const writes: string[] = []
  await page.route('**/api/v1/ods/import-batches', async (r) => {
    const req = r.request()
    expect(req.method()).toBe('POST')
    expect(req.headers()['x-csrf-token']).toBe('test-only-token-1')
    expect(req.headers()['idempotency-key']).toBeTruthy()
    const form = await new Response(new Uint8Array(req.postDataBuffer()!), {
      headers: { 'Content-Type': req.headers()['content-type']! },
    }).formData()
    expect(form.has('batch_name')).toBe(false)
    writes.push(String(form.get('institution_id')))
    await success(
      r,
      {
        batch_id: '24',
        batch_no: 'B20261218-0012',
        accepted_count: 1,
        rejected_count: 0,
        duplicate_count: 0,
        files: [{ index: 0, result: 'ACCEPTED', file_id: '35', task_id: '65' }],
      },
      202,
    )
  })
  await page.goto('/ods')
  const entry = button(page, '新建导入批次')
  await expect(entry).toBeVisible()
  await entry.click()
  const d = page.getByRole('dialog')
  await expect(d.getByLabel('批次名称')).toHaveCount(0)
  await d.getByRole('combobox', { name: '医疗机构' }).click()
  await page.getByRole('option', { name: institution.institution_name }).click()
  expect(
    s.reads.some(
      (u) =>
        u.pathname === prefix + '/institution-options' &&
        u.searchParams.get('purpose') === 'upload',
    ),
  ).toBe(true)
  await d.locator('input[type=file]').setInputFiles({
    name: 'example.xlsx',
    mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    buffer: Buffer.from([1, 2, 3]),
  })
  const count = () => s.reads.filter((x) => x.pathname === prefix + '/summary').length
  const before = count()
  await button(page, '提交导入').click()
  await expect(d).toContainText('B20261218-0012')
  await page.screenshot({ path: info.outputPath('upload-only.png') })
  await expect.poll(count).toBeGreaterThan(before)
  expect(writes).toEqual(['101'])
  expect(s.forbidden).toEqual([])
})
test('S7 重新导入仅允许服务端建议，写入拒绝后撤权不重放', async ({ page }) => {
  const access = await grants(page, 'view', 'reprocess')
  const s = await scenario(page)
  s.file.file_name = '文件 31.xlsx'
  s.post = async (r) => {
    access.leaves = ['view']
    await failure(r, 403, 'AUTH_FORBIDDEN')
  }
  await page.goto(fileURL)
  await expect(button(page, '重新导入')).toBeEnabled()
  await expect(button(page, '作废文件')).toHaveCount(0)
  const before = access.checks
  await (await confirm(page)).click()
  await expect(button(page, '重新导入')).toHaveCount(0)
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.getByRole('heading', { name: '文件 31.xlsx' })).toBeVisible()
  expect(access.checks - before).toBe(1)
  expect(s.writes.map((r) => r.url())).toEqual([
    'http://127.0.0.1:5178' + filePath + '/retry-failed-rows?expected_latest_task_id=' + parentId,
  ])
  expect(access.forbidden).toEqual([])
})
test('S7 轮询中全部撤权，停止跟踪并清除文件', async ({ page }) => {
  await page.clock.install()
  const access = await grants(page, 'view')
  const s = await scenario(page)
  activate(s)
  s.file.file_name = '文件 31.xlsx'
  let calls = 0
  await page.route('**/import-tasks/' + pending.id, (r) => {
    calls++
    if (calls === 1) return success(r, pending)
    access.leaves = []
    return failure(r, 403, 'AUTH_FORBIDDEN')
  })
  await page.goto(fileURL)
  await expect(page.getByRole('heading', { name: '文件 31.xlsx' })).toBeVisible()
  await expect.poll(() => calls).toBe(1)
  await expect(page.getByText(/本次.*成功/).first()).toBeVisible()
  await page.clock.fastForward(90000)
  await expect(page.getByRole('heading', { name: '暂无访问权限' })).toBeVisible()
  const before = access.reads.length
  await page.clock.fastForward(90000)
  await expect(page.locator('body')).not.toContainText('文件 31.xlsx')
  expect(calls).toBe(2)
  expect(access.reads).toHaveLength(before)
})
