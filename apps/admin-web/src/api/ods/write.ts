import type { operations } from '@/types/generated/openapi'
import { isRecord, request, RequestError } from '@/utils/request'
import { mockMode, path } from './index'
import { url } from '@/utils/query'
import { enabled } from './availability'
import { batchDetail, fileDetail, odsId, task, type Schema, type Guard } from './validate'
type Create = operations['create_ods_import_batch']
type Multipart = Create['requestBody']['content']['multipart/form-data']
export type Upload = Omit<Multipart, 'files'> & { files: File[] }
export function acceptsUpload(file: File) {
  return file.name.toLowerCase().endsWith('.xlsx')
}
type Receipt = Schema['UploadReceipt']
export type Results = Receipt['files']
type Denied = NonNullable<Schema['UploadInvalid']['files']>
export class Refusal extends RequestError {
  constructor(
    error: RequestError,
    readonly files: Denied,
  ) {
    super('本次没有文件受理', error.code, error.status, error.requestId)
  }
}
function validFiles(value: unknown, count: number): value is Results {
  return (
    Array.isArray(value) &&
    value.length === count &&
    value.every((f, i) => {
      if (!isRecord(f) || f.index !== i) return false
      switch (f.result) {
        case 'ACCEPTED':
          return odsId(f.file_id) && odsId(f.task_id)
        case 'DUPLICATE':
          return odsId(f.existing_batch_id) && odsId(f.existing_file_id)
        case 'REJECTED':
          return typeof f.reason_code === 'string'
        default:
          return false
      }
    })
  )
}
export function receiptGuard(count: number): Guard<Receipt> {
  return (v): v is Receipt => {
    if (
      !isRecord(v) ||
      !odsId(v.batch_id) ||
      typeof v.batch_no !== 'string' ||
      !v.batch_no ||
      !validFiles(v.files, count)
    )
      return false
    const accepted = v.files.filter((f) => f.result === 'ACCEPTED')
    return (
      accepted.length > 0 &&
      accepted.length === v.accepted_count &&
      new Set(accepted.map((f) => f.file_id)).size === accepted.length &&
      new Set(accepted.map((f) => f.task_id)).size === accepted.length &&
      v.files.filter((f) => f.result === 'DUPLICATE').length === v.duplicate_count &&
      v.files.filter((f) => f.result === 'REJECTED').length === v.rejected_count
    )
  }
}
export function refusal(error: RequestError, body: unknown, count: number) {
  if (
    !isRecord(body) ||
    body.data !== null ||
    typeof body.message !== 'string' ||
    !error.requestId ||
    body.request_id !== error.requestId ||
    body.code !== error.code ||
    !validFiles(body.files, count)
  )
    return error
  const denied = body.files.filter((f) => f.result !== 'ACCEPTED')
  if (denied.length !== count) return error
  const invalid = denied.some((f) => f.result === 'REJECTED')
  if (
    (error.status === 409 && !invalid && error.code === 'ODS_FILE_DUPLICATE') ||
    (error.status === 422 && invalid && error.code === 'ODS_INVALID_FILE')
  )
    return new Refusal(error, denied)
  return error
}
function envelope<T>(guard: Guard<T>) {
  return (v: unknown): v is { data: T } =>
    isRecord(v) && v.code === 'SUCCESS' && typeof v.message === 'string' && guard(v.data)
}
export type Session = { csrf: string; signal: AbortSignal; lifetime: AbortSignal }
export async function upload(
  input: Upload,
  key: Create['parameters']['header']['Idempotency-Key'],
  session: Session,
) {
  const { files, ...fields } = input
  if (!odsId(input.institution_id) || !files.length || !/^[!-~]{1,64}$/.test(key))
    throw new RequestError('上传参数无效', 'INVALID_INPUT', 422)
  if (import.meta.env.DEV && mockMode)
    return (await import('./preview')).create(input, key, session)
  if (!files.every(acceptsUpload)) throw new RequestError('仅支持 .xlsx 文件', 'INVALID_INPUT', 422)
  const body = new FormData()
  for (const [name, value] of Object.entries(fields)) if (value) body.append(name, value)
  for (const file of files) body.append('files', file)
  const result = await request.json(
    {
      method: 'post',
      path: path('/api/v1/ods/import-batches'),
      body,
      csrf: session.csrf,
      signal: session.signal,
      idempotencyKey: key,
      mapFailure: (e, b) => refusal(e, b, files.length),
    },
    202,
    envelope(receiptGuard(files.length)),
  )
  return result.data
}
export type TaskAction = 'retry' | 'rescan'
export async function startTask(
  action: TaskAction,
  id: string,
  { csrf, signal }: Session,
  latest: string,
) {
  if (enabled[action] !== true) throw new RequestError('该操作暂未开放', 'ODS_NOT_READY', 503)
  if (!odsId(latest)) throw new RequestError('前序任务无效', 'INVALID_INPUT', 422)
  const target = path(
    action === 'retry'
      ? '/api/v1/ods/files/{file_id}/retry-failed-rows'
      : '/api/v1/ods/files/{file_id}/rescan',
    id,
  )
  const query = { expected_latest_task_id: latest } satisfies NonNullable<
    operations['retry_ods_failed_rows' | 'rescan_ods_file']['parameters']['query']
  >
  const response = await request.json(
    { method: 'post', path: url(target, query), csrf, signal },
    202,
    envelope(
      (v): v is Schema['ImportTask'] =>
        task(v) &&
        v.file_id === id &&
        v.task_type === (action === 'retry' ? 1 : 2) &&
        v.parent_task_id === latest &&
        v.id !== latest,
    ),
  )
  return response.data
}
export type VoidScope = 'file' | 'batch'
export type VoidResult = Schema['FileDetail'] | Schema['BatchDetail']
type VoidRequest = operations[
  'void_ods_file' | 'void_ods_import_batch']['requestBody']['content']['application/json']

export function reasonLength(value: string) {
  return Array.from(value.trim()).length
}
export async function invalidate(
  scope: VoidScope,
  id: string,
  reason: string,
  session: Session,
  masked = false,
): Promise<VoidResult> {
  if ((scope !== 'file' && scope !== 'batch') || !enabled[scope])
    throw new RequestError('作废暂未开放', 'ODS_NOT_READY', 503)
  const length = reasonLength(reason)
  if (!odsId(id) || !length || length > 255)
    throw new RequestError('作废参数无效', 'INVALID_INPUT', 422)
  const body = { void_reason: reason.trim() } satisfies VoidRequest
  if (import.meta.env.DEV && mockMode)
    return (await import('./preview')).voidPreview(scope, id, body.void_reason, session)
  const target = path(
    scope === 'file'
      ? '/api/v1/ods/files/{file_id}/void'
      : '/api/v1/ods/import-batches/{batch_id}/void',
    id,
  )
  const response = await request.json(
    { method: 'post', path: target, body, csrf: session.csrf, signal: session.signal },
    200,
    envelope((v): v is VoidResult =>
      scope === 'file'
        ? fileDetail(v) &&
          v.id === id &&
          !!v.voided_at &&
          !!v.voided_by?.trim() &&
          (v.void_reason === body.void_reason || (masked && v.void_reason === null)) &&
          v.recommended_action == null &&
          v.action_block_reason === 'VOIDED'
        : batchDetail(v) &&
          v.id === id &&
          v.status === 6 &&
          v.file_count === 0 &&
          v.success_rows === 0 &&
          v.failed_rows === 0 &&
          v.total_rows === 0,
    ),
  )
  return response.data
}
