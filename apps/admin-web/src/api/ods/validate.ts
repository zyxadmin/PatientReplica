import type { components } from '@/types/generated/openapi'
import { timestamp } from '@/utils/query'
import { isRecord } from '@/utils/request'

export type Schema = components['schemas']
export type Guard<T> = (value: unknown) => value is T
type Check = (v: unknown) => boolean
const text = (v: unknown) => typeof v === 'string'
const count = (v: unknown): v is number =>
  typeof v === 'number' && Number.isSafeInteger(v) && v >= 0
const positive = (v: unknown) => count(v) && v > 0
const flag = (v: unknown) => typeof v === 'boolean'
const nullable = (check: Check) => (v: unknown) => v === null || check(v)
const optional = (check: Check) => (v: unknown) => v == null || check(v)
const array = (check: Check) => (v: unknown) => Array.isArray(v) && v.every(check)
const oneOf =
  (...items: unknown[]) =>
  (v: unknown) =>
    items.includes(v)
const maybeText = nullable(text),
  maybeDate = nullable(timestamp)
const state = oneOf(0, 1, 2, 3, 4, 5)
const headers = array(array(maybeText))
export function odsId(v: unknown): v is string {
  return (
    typeof v === 'string' &&
    /^[1-9]\d{0,19}$/.test(v) &&
    (v.length < 20 || v <= '18446744073709551615')
  )
}
function fields<T>(rules: { [K in keyof T]-?: Check }): Guard<T> {
  const entries = Object.entries<Check>(rules)
  return (v): v is T => isRecord(v) && entries.every(([key, check]) => check(v[key]))
}
export const summary = fields<Schema['OdsSummary']>({
  batch_count: count,
  business_sheet_count: count,
  failed_rows: count,
  file_count: count,
  institution_count: count,
  running_task_count: count,
  success_rows: count,
  total_rows: count,
  updated_at: timestamp,
  waiting_task_count: count,
  warning_count: count,
})
const common = {
  id: odsId,
  success_rows: count,
  failed_rows: count,
  total_rows: count,
  status: state,
}
const batchFields = {
  ...common,
  batch_name: maybeText,
  batch_no: text,
  created_at: timestamp,
  data_start_date: maybeText,
  data_end_date: maybeText,
  file_count: count,
  institution_id: odsId,
  institution_name: text,
  status: oneOf(0, 1, 2, 3, 4, 5, 6),
}
export const batch = fields<Schema['BatchRow']>(batchFields)
export const batchDetail = fields<Schema['BatchDetail']>({
  ...batchFields,
  created_by: text,
  remark: maybeText,
  updated_at: timestamp,
})
const fileFields = {
  ...common,
  batch_id: odsId,
  created_at: timestamp,
  file_name: text,
  file_size: count,
  file_type: oneOf('XLS', 'XLSX'),
  scan_complete: flag,
  sheet_count: count,
  voided_at: maybeDate,
}
export const file = fields<Schema['FileRow']>(fileFields)
export const blockReasons = {
  ACTIVE_TASK: '任务等待中或正在导入，无需重复提交。',
  VOIDED: '文件已作废，仅可查看历史记录。',
  NO_ACTION: '当前没有可重新导入的数据。',
  STRUCTURE_ERROR: '文件结构异常，请检查表头和字段字典。',
  ORIGINAL_INVALID: '原始文件不可用，请联系管理员核查原件。',
  RESOURCE_LIMIT: '文件超出处理限制，请联系管理员核查。',
  CONTENT_CONFLICT: '文件内容与已导入数据不一致，请联系管理员核查。',
  NOT_READY: '重新导入服务尚未就绪，请稍后刷新。',
} satisfies Record<Schema['BlockReason'], string>
const validReason = optional(oneOf(...Object.keys(blockReasons)))
const validAction = optional(oneOf('RETRY_FAILED_ROWS', 'RESCAN'))
const patientSheet = fields<Schema['PatientSheet']>({
  sheet_id: odsId,
  sheet_no: positive,
  sheet_name: text,
  data_domain: maybeText,
  queryable: flag,
  matched_count: nullable(count),
  reason: maybeText,
  first_cursor: maybeText,
})
const patientDomain = fields<Schema['PatientDomain']>({
  data_domain: text,
  matched_count: count,
  complete: flag,
})
const patientTrace = fields<Schema['PatientTrace']>({
  complete: flag,
  matched_total: count,
  warnings: array(text),
  sheets: array(patientSheet),
  domains: array(patientDomain),
})
export const fileDetail = fields<Schema['FileDetail']>({
  ...fileFields,
  patient_trace: optional(patientTrace),
  latest_task_id: optional(odsId),
  action_block_reason: validReason,
  recommended_action: validAction,
  file_hash: (v) => text(v) && /^[a-f0-9]{64}$/.test(v),
  institution_id: odsId,
  updated_at: timestamp,
  uploaded_by: text,
  void_reason: maybeText,
  voided_by: maybeText,
})
// 新版本的未知建议或阻止原因不能授权写入，其他已知字段仍须完整校验。
export function readableFile(v: unknown): v is Schema['FileDetail'] {
  if (!isRecord(v)) return false
  if (!validReason(v.action_block_reason) || !validAction(v.recommended_action)) {
    v.recommended_action = null
    if (!validReason(v.action_block_reason)) v.action_block_reason = null
  }
  return fileDetail(v)
}
const sheetFields = {
  ...common,
  data_domain: maybeText,
  file_id: odsId,
  scan_complete: flag,
  sheet_name: text,
  sheet_no: count,
  sheet_type: oneOf('BUSINESS', 'DICTIONARY', 'UNKNOWN'),
}
export const sheet = fields<Schema['SheetRow']>(sheetFields)
export const sheetDetail = fields<Schema['SheetDetail']>({
  ...sheetFields,
  data_start_row: nullable(positive),
  header_end_row: nullable(positive),
  header_merges: nullable(array(text)),
  header_row: nullable(positive),
  headers: nullable(headers),
})
export const task = fields<Schema['ImportTask']>({
  ...common,
  next_dispatch_at: optional(timestamp),
  dispatch_error_code: optional(oneOf('DISPATCH_EXHAUSTED', 'WAITING_TIMEOUT')),
  created_at: timestamp,
  current_sheet_name: maybeText,
  file_id: odsId,
  finished_at: maybeDate,
  parent_task_id: nullable(odsId),
  processed_rows: count,
  progress_percent: nullable((v) => typeof v === 'number' && v >= 0 && v <= 100),
  retry_count: count,
  scan_complete: flag,
  started_at: maybeDate,
  task_type: oneOf(0, 1, 2),
  total_rows: nullable(count),
})
const issueFields = {
  id: odsId,
  batch_id: odsId,
  column_no: nullable(positive),
  created_at: timestamp,
  error_code: text,
  error_level: oneOf(1, 2, 3),
  error_message: text,
  error_stage: oneOf('READ', 'HEADER', 'PARSE', 'WRITE'),
  file_id: odsId,
  retryable: flag,
  row_no: nullable(positive),
  severity: oneOf(1, 2),
  sheet_id: nullable(odsId),
  sheet_name: maybeText,
  status: oneOf(0, 1),
  task_id: odsId,
}
export const issue = fields<Schema['ImportIssue']>(issueFields)
export const issueDetail = fields<Schema['IssueDetail']>({
  ...issueFields,
  cell_address: maybeText,
  resolved_at: maybeDate,
  resolved_task_id: nullable(odsId),
})
export const entry = fields<Schema['DictionaryEntry']>({
  category: maybeText,
  column_no: nullable(positive),
  data_domain: maybeText,
  data_type: maybeText,
  field_name: maybeText,
  priority: maybeText,
  remark: maybeText,
  row_no: positive,
  sequence: maybeText,
  sheet_name: maybeText,
  unit: maybeText,
})
const column = fields<Schema['OdsColumn']>({
  category: maybeText,
  column_no: positive,
  dictionary_row_no: (v) => v === undefined || nullable(positive)(v),
  field_name: maybeText,
})
const row = fields<Schema['RawRow']>({ id: odsId, raw_data: array(maybeText), row_no: positive })
const records = fields<Schema['RecordPage']>({
  columns: array(column),
  data_domain: maybeText,
  header_merges: array(text),
  headers,
  items: array(row),
  next_cursor: nullable((v) => text(v) && !!v),
  sheet_id: odsId,
  sheet_name: text,
})
export function recordGuard(
  id: string,
  selected: number[],
  limit: number,
  start = 1,
): Guard<Schema['RecordPage']> {
  const expected = [...selected].sort((a, b) => a - b)
  return (v): v is Schema['RecordPage'] =>
    records(v) &&
    v.sheet_id === id &&
    v.items.length <= limit &&
    (!expected.length || v.columns.length === expected.length) &&
    v.columns.every((col, i) => col.column_no === (expected[i] ?? i + 1)) &&
    v.items.every(
      (r, i) =>
        r.raw_data.length === v.columns.length &&
        r.row_no >= start &&
        r.row_no > (v.items[i - 1]?.row_no ?? 0),
    )
}
export function pageGuard<T>(
  guard: Guard<T>,
  query: { page?: number; page_size?: number },
  matches?: (item: T) => boolean,
) {
  return (v: unknown): v is { items: T[]; page: number; page_size: number; total: number } =>
    isRecord(v) &&
    v.page === (query.page ?? 1) &&
    v.page_size === (query.page_size ?? 20) &&
    count(v.total) &&
    Array.isArray(v.items) &&
    v.items.length <= Math.min(v.total, v.page_size) &&
    v.items.every((item) => guard(item) && (!matches || matches(item)))
}
