import type { operations } from '@/types/generated/openapi'
import { isRecord, request, RequestError } from '@/utils/request'
import { mockMode, path } from './index'
import { actionsEnabled } from './availability'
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
export function requireActions() {
  if (!actionsEnabled) throw new RequestError('该操作暂未开放', 'ODS_NOT_READY', 503)
}
export async function startTask(
  action: TaskAction,
  id: string,
  { csrf, signal, lifetime }: Session,
) {
  requireActions()
  const target = path(
    action === 'retry'
      ? '/api/v1/ods/files/{file_id}/retry-failed-rows'
      : '/api/v1/ods/files/{file_id}/rescan',
    id,
  )
  if (import.meta.env.DEV && mockMode)
    return (await import('./preview')).start(action, id, { csrf, signal, lifetime })
  const response = await request.json(
    { method: 'post', path: target, csrf, signal },
    202,
    envelope(
      (v): v is Schema['ImportTask'] =>
        task(v) && v.file_id === id && v.task_type === (action === 'retry' ? 1 : 2),
    ),
  )
  return response.data
}
export async function invalidate(
  scope: 'file' | 'batch',
  id: string,
  reason: string,
  session: Session,
) {
  requireActions()
  const target = path(
    scope === 'file'
      ? '/api/v1/ods/files/{file_id}/void'
      : '/api/v1/ods/import-batches/{batch_id}/void',
    id,
  )
  const body: Schema['OdsVoid'] = { void_reason: reason.trim() }
  if (!body.void_reason || body.void_reason.length > 255)
    throw new RequestError('作废原因无效', 'INVALID_INPUT', 422)
  if (import.meta.env.DEV && mockMode)
    return (await import('./preview')).invalidate(scope, id, body.void_reason, session)
  const response = await request.json(
    { method: 'post', path: target, body, csrf: session.csrf, signal: session.signal },
    200,
    envelope((v): v is Schema['BatchDetail'] | Schema['FileDetail'] =>
      scope === 'file'
        ? fileDetail(v) && v.id === id && !!v.voided_at
        : batchDetail(v) && v.id === id && v.status === 6,
    ),
  )
  return response.data
}
