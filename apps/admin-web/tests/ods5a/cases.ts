import type { Page, Request, Route } from '@playwright/test'
import { expect, success, prefix } from '../e2e/ods-api'
import { batchPath, filePath, fileURL, button, sample } from '../e2e/ods-fourth'
import type { Schema } from '../../src/api/ods/validate'
import { exampleId } from '../../src/api/ods/sample'
export { batchPath, filePath, fileURL, button, exampleId, prefix, success }
export const batchURL = '/ods?batch=' + exampleId
export const filesPath = batchPath + '/files'
export const uploadPath = prefix + '/import-batches'
export const scopePath = { file: filePath, batch: batchPath }
export const label = { file: '作废文件', batch: '整批作废' }
export type Scope = keyof typeof label
export const reason = '虚构样例修订'
export const end = '2026-12-21T03:14:15Z'
const primary = sample(filePath)
const second = sample(prefix + '/files/32')
const batch = sample(batchPath)
const summary = sample(prefix + '/summary')
if (
  !('file_hash' in primary) ||
  !('file_hash' in second) ||
  !('batch_no' in batch) ||
  !('batch_count' in summary)
)
  throw Error('缺少模板')
export const first: Schema['FileDetail'] = {
  ...primary,
  latest_task_id: '61',
  recommended_action: 'RETRY_FAILED_ROWS',
  action_block_reason: null,
}
export const other: Schema['FileDetail'] = {
  ...second,
  latest_task_id: '62',
  recommended_action: null,
  action_block_reason: 'NO_ACTION',
}
export const initial: Schema['BatchDetail'] = batch
export const metrics: Schema['OdsSummary'] = summary
export function marked(file: Schema['FileDetail'], why = reason): Schema['FileDetail'] {
  return {
    ...file,
    voided_at: end,
    updated_at: end,
    void_reason: why,
    voided_by: '模拟处置员',
    recommended_action: null,
    action_block_reason: 'VOIDED',
  }
}
export const empty: Schema['BatchDetail'] = {
  ...initial,
  status: 6,
  file_count: 0,
  success_rows: 0,
  failed_rows: 0,
  total_rows: 0,
  updated_at: end,
}
export const afterFile: Schema['BatchDetail'] = {
  ...initial,
  status: 2,
  file_count: 1,
  success_rows: 80,
  failed_rows: 0,
  total_rows: 80,
  updated_at: end,
}
export const afterFirst: Schema['OdsSummary'] = {
  ...metrics,
  file_count: 3,
  success_rows: 240,
  total_rows: 240,
  failed_rows: 0,
  warning_count: 0,
  business_sheet_count: 6,
  updated_at: end,
}
export const afterAll: Schema['OdsSummary'] = {
  ...afterFirst,
  batch_count: 2,
  file_count: 2,
  institution_count: 2,
  success_rows: 160,
  total_rows: 160,
  business_sheet_count: 4,
}
function fileRow(f: Schema['FileDetail']): Schema['FileRow'] {
  const {
    id,
    batch_id,
    file_name,
    file_size,
    file_type,
    sheet_count,
    status,
    success_rows,
    total_rows,
    failed_rows,
    scan_complete,
    created_at,
    voided_at,
  } = f
  return {
    id,
    batch_id,
    file_name,
    file_size,
    file_type,
    sheet_count,
    status,
    success_rows,
    total_rows,
    failed_rows,
    scan_complete,
    created_at,
    voided_at,
  }
}
// 每个测试指定前后快照和 POST 返回值，夹具不判断作废资格。
export async function scenario(page: Page) {
  const state = {
    files: [{ ...first }, { ...other }],
    batch: { ...initial },
    summary: { ...metrics },
    reads: [] as URL[],
    writes: [] as Request[],
    post: async (r: Route) => r.abort('failed'),
  }
  await page.route('**/api/v1/ods/**', async (r) => {
    const request = r.request(),
      u = new URL(request.url()),
      path = u.pathname
    expect(u.origin).toBe('http://127.0.0.1:5178')
    if (request.method() !== 'GET') {
      state.writes.push(request)
      return state.post(r)
    }
    state.reads.push(u)
    expect(request.headers()['x-csrf-token']).toBeUndefined()
    if (path === batchPath) return success(r, state.batch)
    if (path === prefix + '/summary') return success(r, state.summary)
    if (path === uploadPath) {
      const base = sample(u.pathname + u.search)
      if (!('items' in base)) throw Error('缺少列表')
      return success(r, {
        ...base,
        items: base.items.map((item) =>
          'batch_no' in item && item.id === exampleId ? state.batch : item,
        ),
      })
    }
    if (path === filesPath) {
      const page = Number(u.searchParams.get('page') || 1),
        page_size = Number(u.searchParams.get('page_size') || 20)
      return success(r, {
        page,
        page_size,
        total: state.files.length,
        items: state.files.slice((page - 1) * page_size, page * page_size).map(fileRow),
      })
    }
    const f = state.files.find((item) => path === prefix + '/files/' + item.id)
    if (f) return success(r, f)
    return r.fallback()
  })
  return state
}
export type Scene = Awaited<ReturnType<typeof scenario>>
export function finish(s: Scene, scope: Scope) {
  if (scope === 'file') {
    s.files = [marked(first), other]
    s.batch = afterFile
    s.summary = afterFirst
    return s.files[0]!
  }
  s.files = s.files.map((f) => (f.voided_at ? f : marked(f)))
  s.batch = empty
  s.summary = afterAll
  return empty
}
export async function open(page: Page, scope: Scope) {
  await page.goto(scope === 'file' ? fileURL : batchURL)
  await expect(
    page.getByRole('heading', {
      name: scope === 'file' ? first.file_name : initial.batch_name!,
      exact: true,
    }),
  ).toBeVisible()
  await expect(
    page.getByLabel(scope === 'file' ? '导入任务列表' : '批次文件列表', { exact: true }),
  ).toBeVisible()
}
export async function begin(page: Page, scope: Scope) {
  const entry = button(page, label[scope])
  await expect(entry).toBeEnabled()
  await entry.click()
  const dialog = page.getByRole('dialog')
  const input = dialog.getByRole('textbox', { name: /作废原因/ })
  await expect(input).toBeVisible()
  return { dialog, input, next: dialog.getByRole('button', { name: '下一步', exact: true }) }
}
export async function confirm(page: Page, scope: Scope, value = reason) {
  const { dialog, input, next } = await begin(page, scope)
  await input.fill(value)
  await next.click()
  const send = dialog.getByRole('button', {
    name: scope === 'file' ? '确认作废文件' : '确认整批作废',
    exact: true,
  })
  await expect(send).toBeEnabled()
  return send
}
export async function hasReads(s: Scene, from: number, ...paths: string[]) {
  for (const path of paths)
    await expect.poll(() => s.reads.slice(from).some((u) => u.pathname === path)).toBe(true)
}
export function checkWrite(req: Request, scope: Scope, token: string, value = reason) {
  expect(req.method()).toBe('POST')
  expect(req.url()).toBe('http://127.0.0.1:5178' + scopePath[scope] + '/void')
  expect(req.headers()['x-csrf-token'] === token).toBe(true)
  expect(req.headers()['content-type']).toContain('application/json')
  const body = req.postDataJSON()
  expect(Object.keys(body)).toEqual(['void_reason'])
  expect(body.void_reason === value).toBe(true)
}
