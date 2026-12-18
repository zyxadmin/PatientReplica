/** 仅供显式开发模式与自动化测试，全部为虚构数据。 */
import type { Schema } from './validate'
const date = '2026-12-18T02:24:00Z'
export const institutions = ['澄川示范医院', '云桥模拟医院', '星河示范中心'].map((name, i) => ({
  id: String(101 + i),
  institution_name: name,
}))
export const exampleId = '18446744073709551615'
const batches: Schema['BatchDetail'][] = ['十二月随访汇总', '门诊记录增量', '历史数据补录'].map(
  (batch_name, i) => ({
    id: i ? String(21 + i) : exampleId,
    batch_name,
    batch_no: 'B2026121' + (8 - i) + '-0001',
    institution_id: institutions[i]!.id,
    institution_name: institutions[i]!.institution_name,
    created_at: date.replace('18T', 18 - i + 'T'),
    created_by: '模拟管理员',
    updated_at: date,
    remark: null,
    data_start_date: '2026-12-01',
    data_end_date: '2026-12-15',
    file_count: i ? 1 : 2,
    status: i === 0 ? 3 : i === 1 ? 1 : 2,
    total_rows: i ? 80 : 180,
    success_rows: i ? 80 : 178,
    failed_rows: i ? 0 : 2,
  }),
)
const files: Schema['FileDetail'][] = [
  '随访记录_12.xlsx',
  '就诊档案_12.xls',
  '门诊记录.xlsx',
  '历史事件.xlsx',
].map((file_name, i) => {
  const b = batches[Math.max(0, i - 1)]!
  return {
    id: String(31 + i),
    batch_id: b.id,
    institution_id: b.institution_id,
    file_name,
    file_size: 358800 + i,
    file_type: i === 1 ? 'XLS' : 'XLSX',
    created_at: b.created_at,
    updated_at: date,
    uploaded_by: b.created_by,
    file_hash: String(i + 1).repeat(64),
    sheet_count: 3,
    voided_at: null,
    voided_by: null,
    void_reason: null,
    scan_complete: i !== 2,
    status: i === 0 ? 3 : i === 2 ? 1 : 2,
    total_rows: i ? 80 : 100,
    success_rows: i ? 80 : 98,
    failed_rows: i ? 0 : 2,
  }
})
const headers = [
  ['基础标识', null, '记录信息', null, '评估', null, null, '补充信息'],
  ['脱敏患者编号', '记录编号', '记录日期', '记录方式', '评分', '说明', '评分', '备注'],
]
const merges = ['A1:B1', 'C1:D1', 'E1:G1']
const sheets: Schema['SheetDetail'][] = files.flatMap((f, i) =>
  ['记录明细', '事件', '字段字典'].map((sheet_name, k): Schema['SheetDetail'] => {
    const business = k !== 2,
      rows = business ? (k ? 20 : f.total_rows - 20) : 0,
      failed = k ? 0 : f.failed_rows
    return {
      id: String(41 + i * 3 + k),
      file_id: f.id,
      sheet_name,
      sheet_no: k + 1,
      sheet_type: business ? 'BUSINESS' : 'DICTIONARY',
      data_domain: business ? (k ? '事件登记明细' : '来源记录明细') : null,
      header_row: 1,
      header_end_row: business ? 2 : 1,
      data_start_row: business ? 3 : 2,
      headers: business ? headers : null,
      header_merges: business ? merges : null,
      scan_complete: f.scan_complete,
      status: failed ? 3 : f.scan_complete ? 2 : 1,
      total_rows: rows,
      success_rows: rows - failed,
      failed_rows: failed,
    }
  }),
)
const tasks: Schema['ImportTask'][] = files.map((f, i) => ({
  id: String(61 + i),
  file_id: f.id,
  task_type: 0,
  created_at: f.created_at,
  started_at: f.created_at,
  finished_at: f.scan_complete ? date : null,
  parent_task_id: null,
  current_sheet_name: f.scan_complete ? null : '记录明细',
  total_rows: f.scan_complete ? f.total_rows : null,
  processed_rows: f.total_rows,
  failed_rows: f.failed_rows,
  success_rows: f.success_rows,
  status: f.status,
  progress_percent: f.scan_complete ? 100 : null,
  retry_count: 0,
  scan_complete: f.scan_complete,
}))
const issues: Schema['IssueDetail'][] = [4, 28, 48].map((row_no, i) => ({
  id: String(71 + i),
  batch_id: exampleId,
  file_id: '31',
  task_id: '61',
  sheet_id: '41',
  sheet_name: '记录明细',
  row_no,
  column_no: i ? null : 1,
  cell_address: i ? null : 'A4',
  error_code: i ? 'ROW_WRITE_FAILED' : 'MISSING_IDENTIFIER',
  error_message: i ? '原始行写入失败' : '脱敏患者编号为空',
  error_stage: i ? 'WRITE' : 'PARSE',
  error_level: 3,
  severity: i ? 1 : 2,
  status: 0,
  retryable: !!i,
  created_at: date,
  resolved_at: null,
  resolved_task_id: null,
}))
function columnsFor(sheet: Schema['SheetDetail']): Schema['OdsColumn'][] {
  return headers[1]!.map((field_name, i) => ({
    field_name,
    category: headers[0]![i < 2 ? 0 : i < 4 ? 2 : i < 7 ? 4 : 7]!,
    column_no: i + 1,
    dictionary_row_no: 2 + i + 8 * (sheet.sheet_no - 1),
  }))
}
function records(sheet: Schema['SheetDetail'], q: URLSearchParams): Schema['RecordPage'] {
  const selected = q.getAll('column_nos').map(Number)
  const columns = columnsFor(sheet).filter(
    (c) => !selected.length || selected.includes(c.column_no),
  )
  const start = Number(q.get('cursor')?.replace('sample-', '') || q.get('start_row') || 3)
  const limit = Number(q.get('limit') || 20)
  const rows = Array.from({ length: sheet.total_rows }, (_, i) => i + 3).filter(
    (n) => n >= start && !(sheet.id === '41' && (n === 28 || n === 48)),
  )
  return {
    sheet_id: sheet.id,
    sheet_name: sheet.sheet_name,
    data_domain: sheet.data_domain,
    headers,
    header_merges: merges,
    columns,
    items: rows.slice(0, limit).map((row_no) => {
      const raw = [
        row_no === 4 && sheet.id === '41' ? null : String(100 + row_no).padStart(7, '0'),
        'R' + String(row_no).padStart(5, '0'),
        '2026-12-0' + (1 + (row_no % 9)),
        row_no % 2 ? '现场' : '电话',
        '3.20',
        '首次',
        row_no === 5 ? '' : '4.80',
        row_no === 3
          ? '已完成本次信息核对，记录方式与来源一致。下次联系时间将在后续登记时补充。'.repeat(8)
          : '已登记',
      ]
      return {
        id: sheet.id + String(row_no),
        row_no,
        raw_data: columns.map((c) => raw[c.column_no - 1]!),
      }
    }),
    next_cursor: rows[limit] ? 'sample-' + rows[limit] : null,
  }
}
function find<T extends { id: string }>(items: T[], id?: string) {
  const item = items.find((v) => v.id === id)
  if (!item) throw new Error('未找到模拟记录')
  return item
}
export function mockRead(target: URL) {
  const q = target.searchParams
  const [resource, id, child] = target.pathname.slice('/api/v1/ods/'.length).split('/')
  function page<T>(data: T[]) {
    const page = Number(q.get('page') || 1),
      page_size = Number(q.get('page_size') || 20)
    return {
      page,
      page_size,
      total: data.length,
      items: data.slice((page - 1) * page_size, page * page_size),
    }
  }
  switch (resource) {
    case 'summary':
      return {
        batch_count: 3,
        file_count: 4,
        institution_count: 3,
        business_sheet_count: 8,
        success_rows: 338,
        total_rows: 340,
        failed_rows: 2,
        warning_count: 1,
        running_task_count: 1,
        waiting_task_count: 0,
        updated_at: date,
      } satisfies Schema['OdsSummary']
    case 'import-batches':
      if (child === 'files') return page(files.filter((f) => f.batch_id === id))
      if (id) return find(batches, id)
      return page(
        batches.filter(
          (b) =>
            b.batch_no.includes(q.get('batch_no') || '') &&
            b.batch_name?.includes(q.get('batch_name') || '') &&
            (!q.has('institution_id') || q.get('institution_id') === b.institution_id) &&
            (!q.has('status') || Number(q.get('status')) === b.status) &&
            (!q.has('data_start_date') || b.data_end_date! >= q.get('data_start_date')!) &&
            (!q.has('data_end_date') || b.data_start_date! <= q.get('data_end_date')!) &&
            (!q.has('created_at_start') ||
              Date.parse(b.created_at) >= Date.parse(q.get('created_at_start')!)) &&
            (!q.has('created_at_end') ||
              Date.parse(b.created_at) < Date.parse(q.get('created_at_end')!)),
        ),
      )
    case 'files': {
      const list = sheets.filter((s) => s.file_id === id)
      if (child === 'sheets') return page(list)
      if (child === 'tasks') return page(tasks.filter((t) => t.file_id === id))
      if (child === 'field-dictionary')
        return page(
          list
            .filter((s) => s.sheet_type === 'BUSINESS')
            .flatMap((s) =>
              columnsFor(s).map((col): Schema['DictionaryEntry'] => ({
                ...col,
                row_no: col.dictionary_row_no!,
                data_domain: s.data_domain,
                sheet_name: s.sheet_name,
                sequence: String(col.column_no),
                data_type: '文本',
                priority: null,
                remark: null,
                unit: null,
              })),
            ),
        )
      return find(files, id)
    }
    case 'sheets':
      return child === 'records' ? records(find(sheets, id), q) : find(sheets, id)
    case 'import-tasks':
      return find(tasks, id)
    case 'import-errors':
      return id
        ? find(issues, id)
        : page(
            issues.filter((item) =>
              Object.entries(item).every(
                ([key, value]) => !q.has(key) || q.get(key) === String(value),
              ),
            ),
          )
    default:
      throw new Error('无此模拟操作')
  }
}
