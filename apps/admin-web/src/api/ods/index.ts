import type { operations, paths } from '@/types/generated/openapi'
import { request, RequestError, isRecord } from '@/utils/request'
import { url } from '@/utils/query'
import * as check from './validate'
import type { Guard } from './validate'
export { odsId } from './validate'
export type { Schema } from './validate'

type Query<K extends keyof operations> = NonNullable<operations[K]['parameters']['query']>
export type BatchQuery = Query<'list_ods_import_batches'>
export type IssueQuery = Query<'list_ods_import_errors'>
export type RecordQuery = Query<'list_ods_raw_records'>
type Pagination = Query<'list_ods_batch_files'>
type GetPath = Extract<keyof paths, `/api/v1/ods/${string}`>
export const mockMode = import.meta.env.DEV && import.meta.env.VITE_ODS_MOCK === 'true'
function invalid(): never {
  throw new RequestError('查询参数无效', 'INVALID_QUERY')
}
export function path(template: GetPath, id?: string) {
  if (!template.includes('{')) return template
  if (!check.odsId(id)) invalid()
  return template.replace(/\{\w+\}/, id)
}
async function read<T>(target: string, guard: Guard<T>, signal: globalThis.AbortSignal) {
  const valid = (body: unknown): body is { data: T } =>
    isRecord(body) &&
    body.code === 'SUCCESS' &&
    typeof body.message === 'string' &&
    guard(body.data)
  if (import.meta.env.DEV && mockMode) {
    const { mockRead } = await import('./preview')
    signal.throwIfAborted()
    const value = mockRead(new URL(target, location.origin))
    if (!guard(value)) throw new RequestError('模拟数据无效', 'INVALID_RESPONSE')
    return value
  }
  return (await request.get(target, valid, signal)).data
}
function detail<T extends { id: string }>(
  template: GetPath,
  id: string,
  guard: Guard<T>,
  signal: globalThis.AbortSignal,
) {
  return read(path(template, id), (v): v is T => guard(v) && v.id === id, signal)
}
export const getSummary = (s: globalThis.AbortSignal) =>
  read(path('/api/v1/ods/summary'), check.summary, s)
export const getBatch = (id: string, s: globalThis.AbortSignal) =>
  detail('/api/v1/ods/import-batches/{batch_id}', id, check.batchDetail, s)
export const getFile = (id: string, s: globalThis.AbortSignal) =>
  detail('/api/v1/ods/files/{file_id}', id, check.readableFile, s)
export const getTask = (id: string, s: globalThis.AbortSignal) =>
  detail('/api/v1/ods/import-tasks/{task_id}', id, check.task, s)
export const getSheet = (id: string, s: globalThis.AbortSignal) =>
  detail('/api/v1/ods/sheets/{sheet_id}', id, check.sheetDetail, s)
export const getIssue = (id: string, s: globalThis.AbortSignal) =>
  detail('/api/v1/ods/import-errors/{error_id}', id, check.issueDetail, s)
export function listInstitutionOptions(
  q: Query<'list_ods_institution_options'>,
  signal: globalThis.AbortSignal,
) {
  const option: Guard<check.Schema['OdsInstitutionOption']> = (
    v,
  ): v is check.Schema['OdsInstitutionOption'] =>
    isRecord(v) &&
    check.odsId(v.id) &&
    typeof v.institution_name === 'string' &&
    !!v.institution_name.trim()
  return read(url(path('/api/v1/ods/institution-options'), q), check.pageGuard(option, q), signal)
}
export function listBatches(q: BatchQuery, s: globalThis.AbortSignal) {
  return read(url(path('/api/v1/ods/import-batches'), q), check.pageGuard(check.batch, q), s)
}
export function listIssues(q: IssueQuery, s: globalThis.AbortSignal) {
  return read(
    url(path('/api/v1/ods/import-errors'), q),
    check.pageGuard(
      check.issue,
      q,
      (item) =>
        (!q.batch_id || item.batch_id === q.batch_id) &&
        (!q.file_id || item.file_id === q.file_id) &&
        (!q.sheet_id || item.sheet_id === q.sheet_id) &&
        (!q.task_id || item.task_id === q.task_id),
    ),
    s,
  )
}
export function listFiles(id: string, q: Pagination, s: globalThis.AbortSignal) {
  return read(
    url(path('/api/v1/ods/import-batches/{batch_id}/files', id), q),
    check.pageGuard(check.file, q, (item) => item.batch_id === id),
    s,
  )
}
export function listSheets(id: string, q: Pagination, s: globalThis.AbortSignal) {
  return read(
    url(path('/api/v1/ods/files/{file_id}/sheets', id), q),
    check.pageGuard(check.sheet, q, (item) => item.file_id === id),
    s,
  )
}
export function listTasks(id: string, q: Pagination, s: globalThis.AbortSignal) {
  return read(
    url(path('/api/v1/ods/files/{file_id}/tasks', id), q),
    check.pageGuard(check.task, q, (item) => item.file_id === id),
    s,
  )
}
export function listDictionary(id: string, q: Pagination, s: globalThis.AbortSignal) {
  return read(
    url(path('/api/v1/ods/files/{file_id}/field-dictionary', id), q),
    check.pageGuard(check.entry, q),
    s,
  )
}
export function recordPath(id: string, query: RecordQuery) {
  const { column_nos: cols, ...rest } = query
  if (query.cursor != null && query.start_row != null) invalid()
  const target = url(path('/api/v1/ods/sheets/{sheet_id}/records', id), rest)
  if (!cols?.length) return target
  if (new Set(cols).size !== cols.length || cols.some((n) => !Number.isSafeInteger(n) || n < 1))
    invalid()
  const params = new URLSearchParams()
  for (const n of cols) params.append('column_nos', String(n))
  return target + (target.includes('?') ? '&' : '?') + params
}
export function listRecords(id: string, q: RecordQuery, s: globalThis.AbortSignal) {
  return read(
    recordPath(id, q),
    check.recordGuard(id, q.column_nos ?? [], q.limit ?? 20, q.start_row ?? 1),
    s,
  )
}
