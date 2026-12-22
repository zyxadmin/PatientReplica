import type { Request, Route } from '@playwright/test'
import type { Schema } from '../../src/api/ods/validate'
import { expect, prefix, success, test as base } from './ods-api'
import sample from './ods-patient-sample'

// 仅摘取指定虚构 Excel 的两组原始行。表序和 ID 对应 Q6，游标为离线占位值。
export const patient = 'SIM-P00119'
export const other = 'SIM-P00001'
export const fileUrl = '/ods?batch=15&file=17&view=patient'
export const file = {
  id: '17',
  batch_id: '15',
  institution_id: '3',
  file_type: 'XLSX',
  file_name: '门诊与随访.xlsx',
  file_hash: '6bbd5fe1d5c2f2caa2bc5599a163484a94a7f90f112590c1005373f9709e8df5',
  file_size: 294288,
  uploaded_by: '测试管理员',
  created_at: '2026-12-22T01:00:00Z',
  updated_at: '2026-12-22T02:00:00Z',
  status: 2,
  scan_complete: true,
  sheet_count: 5,
  total_rows: 5000,
  success_rows: 5000,
  failed_rows: 0,
  voided_at: null,
  voided_by: null,
  void_reason: null,
} satisfies Schema['FileDetail']

export function summary(number = patient, version = 'first') {
  const sheets = sample.map((s, i) => {
    const count = s.records.filter((r) => r.values[0] === number).length
    return {
      sheet_id: String(37 + i),
      sheet_no: i + 2,
      sheet_name: s.name,
      data_domain: s.domain,
      queryable: true,
      reason: null,
      matched_count: count,
      first_cursor: count ? version + '.' + i : null,
    }
  })
  const trace = {
    sheets,
    complete: true,
    warnings: [] as string[],
    matched_total: sheets.reduce((sum, s) => sum + s.matched_count, 0),
    domains: sheets.map(({ data_domain, matched_count }) => ({
      data_domain,
      matched_count,
      complete: true,
    })),
  }
  const response = { ...file, patient_trace: trace }
  return response satisfies Schema['FileDetail']
}

export function records(i = 0, number = patient): Schema['RecordPage'] {
  const s = sample[i]!
  const merges: string[] = []
  const groups = s.groups.map((name, n) => {
    if (name === s.groups[n - 1]) return null
    const end = s.groups.lastIndexOf(name)
    if (end > n)
      merges.push(String.fromCharCode(65 + n) + '1:' + String.fromCharCode(65 + end) + '1')
    return name
  })
  const offset = sample.slice(0, i).reduce((sum, sheet) => sum + sheet.headers.length, 2)
  return {
    sheet_id: String(37 + i),
    sheet_name: s.name,
    data_domain: s.domain,
    headers: [groups, s.headers],
    header_merges: merges,
    next_cursor: null,
    columns: s.headers.map((field_name, n) => ({
      column_no: n + 1,
      field_name,
      category: s.groups[n]!,
      dictionary_row_no: offset + n,
    })),
    items: s.records
      .filter((r) => r.values[0] === number)
      .map((r) => ({
        id: String((i + 1) * 10000 + r.line),
        row_no: r.line,
        raw_data: r.values,
      })),
  }
}

type Reply = (route: Route) => Promise<void>
type Step = {
  number: string
  reply: Reply
  detail?: { sheet: string; cursor: string; columns: number[] }
}
export function stats(number: string, reply: Reply): Step {
  return { number, reply }
}
export function detail(
  number: string,
  sheet: string,
  cursor: string,
  reply: Reply,
  columns: number[] = [],
): Step {
  return { number, reply, detail: { sheet, cursor, columns } }
}
export const ok =
  (data: unknown): Reply =>
  (route) =>
    success(route, data)

export async function checkQuery(request: Request, step: Step) {
  const url = new URL(request.url())
  expect(url.origin).toBe('http://127.0.0.1:5178')
  expect(request.method()).toBe('GET')
  expect(request.postData()).toBeNull()
  const headers = (await request.headersArray()).filter((h) => /^x-ods-/i.test(h.name))
  const values = (key: string) =>
    headers.filter((h) => h.name.toLowerCase() === key).map((h) => h.value)
  expect(values('x-ods-patient-no')).toEqual([
    Buffer.from(step.number, 'utf8').toString('base64url'),
  ])
  expect(values('x-ods-file-id')).toEqual(step.detail ? ['17'] : [])
  if (!step.detail) {
    expect(url.pathname).toBe(prefix + '/files/17')
    expect(url.search).toBe('')
    return
  }
  const { sheet, cursor, columns } = step.detail
  expect(url.pathname).toBe(prefix + '/sheets/' + sheet + '/records')
  const q = url.searchParams
  expect(q.getAll('cursor')).toEqual([cursor])
  expect(q.getAll('limit')).toEqual(['20'])
  expect(q.getAll('column_nos')).toEqual(columns.map(String))
  expect(q.size).toBe(2 + columns.length)
}

export const test = base.extend<{ wire: Step[] }>({
  wire: async ({ page }, use, info) => {
    const steps: Step[] = []
    let initial = true
    await page.route('**/api/v1/ods/**', async (route) => {
      const request = route.request()
      const url = new URL(request.url())
      const path = url.pathname.slice(prefix.length)
      const headers = request.headers()
      const scoped = 'x-ods-patient-no' in headers || 'x-ods-file-id' in headers
      if (!scoped && path === '/files/17' && initial) {
        initial = false
        expect(request.method()).toBe('GET')
        expect(url.search).toBe('')
        return success(route, file)
      }
      // 表头缺失时也只能读取当前患者的记录。允许只读的工作表元数据请求。
      if (!scoped && /^\/sheets\/(3[789]|40)$/.test(path)) {
        expect(request.method()).toBe('GET')
        const s = summary().patient_trace.sheets[Number(path.slice(-2)) - 37]!
        return success(route, {
          id: s.sheet_id,
          file_id: '17',
          sheet_name: s.sheet_name,
          sheet_no: s.sheet_no,
          data_domain: s.data_domain,
          sheet_type: 'BUSINESS',
          header_row: 1,
          header_end_row: 2,
          data_start_row: 3,
          headers: null,
          header_merges: null,
          status: 2,
          scan_complete: true,
          total_rows: 1000,
          success_rows: 1000,
          failed_rows: 0,
        } satisfies Schema['SheetDetail'])
      }
      if (!scoped && path !== '/files/17' && !path.endsWith('/records')) return route.fallback()
      const step = steps.shift()
      if (!step) throw new Error('出现计划外查询或普通记录回退')
      await checkQuery(request, step)
      return step.reply(route)
    })
    await use(steps)
    if (info.status === 'passed') expect(steps.length, '预期的查询尚未发出').toBe(0)
  },
})
