/** 显式开发模式。只保留虚构元数据和摘要，无 Worker，受理后保持等待。 */
import { institutions, mockRead as seed } from './sample'
import { batchDetail, fileDetail, task, type Schema } from './validate'
import {
  acceptsUpload,
  requireActions,
  Refusal,
  type Session,
  type Upload,
  type TaskAction,
} from './write'
import { RequestError } from '@/utils/request'
type Batch = Schema['BatchDetail']
type FileData = Schema['FileDetail']
type Task = Schema['ImportTask']
const now = () => new Date().toISOString()
const url = (suffix: string) => new URL('/api/v1/ods/' + suffix, location.origin)
function rows(suffix: string): unknown[] {
  const response = seed(url(suffix))
  if (!('items' in response)) throw new Error()
  return structuredClone(response.items)
}
function initial() {
  const batches = rows('import-batches').filter(batchDetail)
  const files = batches.flatMap((b) => rows('import-batches/' + b.id + '/files').filter(fileDetail))
  const tasks = files.flatMap((f) => rows('files/' + f.id + '/tasks').filter(task))
  return { batches, files, tasks, receipts: new Map<string, Schema['UploadReceipt']>() }
}
let state = initial(),
  sequence = 1000
const next = () => String(++sequence)
const sessions = new WeakSet<AbortSignal>()
function session(s: Session) {
  s.signal.throwIfAborted()
  const current = state
  if (sessions.has(s.lifetime)) return current
  sessions.add(s.lifetime)
  s.lifetime.addEventListener(
    'abort',
    () => {
      if (current === state) state = initial()
    },
    { once: true },
  )
  return current
}
function conflict(): never {
  throw new RequestError('状态冲突', 'ODS_CONFLICT', 409)
}
function total(files: FileData[]) {
  const active = files.filter((f) => !f.voided_at)
  const sum = (key: 'success_rows' | 'total_rows' | 'failed_rows') =>
    active.reduce((n, f) => n + f[key], 0)
  return {
    file_count: active.length,
    total_rows: sum('total_rows'),
    success_rows: sum('success_rows'),
    failed_rows: sum('failed_rows'),
  }
}
function update(batch: Batch) {
  const list = state.files.filter((f) => f.batch_id === batch.id && !f.voided_at)
  Object.assign(batch, total(list))
  batch.status = !list.length
    ? 6
    : list.some((f) => f.status === 1)
      ? 1
      : list.some((f) => f.status === 0)
        ? 0
        : batch.failed_rows
          ? 3
          : 2
  batch.updated_at = now()
}
function enqueue(f: FileData, type: Task['task_type']) {
  const t: Task = {
    id: next(),
    file_id: f.id,
    created_at: now(),
    task_type: type,
    parent_task_id: state.tasks.find((t) => t.file_id === f.id)?.id ?? null,
    status: 0,
    processed_rows: 0,
    success_rows: 0,
    failed_rows: 0,
    scan_complete: false,
    started_at: null,
    finished_at: null,
    total_rows: null,
    current_sheet_name: null,
    progress_percent: null,
    retry_count: 0,
  }
  f.status = 0
  state.tasks.unshift(t)
  return t
}
async function hash(file: File) {
  const bytes = await crypto.subtle.digest('SHA-256', await file.arrayBuffer())
  return Array.from(new Uint8Array(bytes), (b) => b.toString(16).padStart(2, '0')).join('')
}
export async function create(input: Upload, key: string, s: Session) {
  const { batches, files, receipts } = session(s)
  const receipt = receipts.get(key)
  if (receipt) return receipt
  const org = institutions.find((item) => item.id === input.institution_id)
  if (!org) conflict()
  const hashes: (string | null)[] = []
  for (const file of input.files) {
    hashes.push(file.size && acceptsUpload(file) ? await hash(file) : null)
    s.signal.throwIfAborted()
  }
  const batch_id = next(),
    batch_no = 'MOCK-' + batch_id
  const result: Schema['UploadReceipt'] = {
    batch_id,
    batch_no,
    accepted_count: 0,
    rejected_count: 0,
    duplicate_count: 0,
    files: [],
  }
  for (const [index, file] of input.files.entries()) {
    const file_hash = hashes[index]
    if (!file_hash) {
      result.files.push({
        index,
        result: 'REJECTED',
        reason_code: file.size ? 'UNSUPPORTED_FILE_TYPE' : 'EMPTY_FILE',
      })
      result.rejected_count++
      continue
    }
    const existing = files.find(
      (f) => f.institution_id === org.id && !f.voided_at && f.file_hash === file_hash,
    )
    if (existing) {
      result.files.push({
        index,
        result: 'DUPLICATE',
        existing_batch_id: existing.batch_id,
        existing_file_id: existing.id,
      })
      result.duplicate_count++
      continue
    }
    const f: FileData = {
      id: next(),
      batch_id,
      institution_id: org.id,
      file_hash,
      file_name: file.name,
      file_type: 'XLSX',
      file_size: file.size,
      sheet_count: 0,
      status: 0,
      total_rows: 0,
      success_rows: 0,
      failed_rows: 0,
      scan_complete: false,
      created_at: now(),
      updated_at: now(),
      uploaded_by: '模拟管理员',
      voided_at: null,
      voided_by: null,
      void_reason: null,
    }
    files.push(f)
    result.files.push({ index, result: 'ACCEPTED', file_id: f.id, task_id: enqueue(f, 0).id })
    result.accepted_count++
  }
  if (!result.accepted_count) {
    const invalid = result.rejected_count > 0
    throw new Refusal(
      new RequestError(
        '未受理',
        invalid ? 'ODS_INVALID_FILE' : 'ODS_FILE_DUPLICATE',
        invalid ? 422 : 409,
        'mock-upload',
      ),
      result.files.filter((r) => r.result !== 'ACCEPTED'),
    )
  }
  batches.unshift({
    id: batch_id,
    batch_no,
    batch_name: input.batch_name || null,
    institution_id: org.id,
    institution_name: org.institution_name,
    data_start_date: input.data_start_date || null,
    data_end_date: input.data_end_date || null,
    remark: input.remark || null,
    created_by: '模拟管理员',
    created_at: now(),
    updated_at: now(),
    status: 0,
    file_count: result.accepted_count,
    total_rows: 0,
    failed_rows: 0,
    success_rows: 0,
  })
  receipts.set(key, result)
  return result
}
export function start(action: TaskAction, id: string, s: Session) {
  requireActions()
  const { files, batches } = session(s)
  const f = files.find((f) => f.id === id)
  if (!f || f.voided_at || f.status < 2 || (action === 'retry' && !f.failed_rows)) conflict()
  const t = enqueue(f, action === 'retry' ? 1 : 2)
  update(batches.find((b) => b.id === f.batch_id)!)
  return t
}
export function invalidate(scope: 'file' | 'batch', id: string, reason: string, s: Session) {
  requireActions()
  const { files, batches } = session(s)
  const targets = files.filter((f) => !f.voided_at && (scope === 'file' ? f.id : f.batch_id) === id)
  if (!targets.length || targets.some((f) => f.status < 2)) conflict()
  const b = batches.find((b) => b.id === targets[0]!.batch_id)!
  for (const file of targets)
    Object.assign(file, {
      voided_by: '模拟管理员',
      voided_at: now(),
      void_reason: reason,
      updated_at: now(),
    })
  update(b)
  return scope === 'file' ? targets[0]! : b
}
function intersects(batch: Batch, query: URLSearchParams) {
  const start = query.get('data_start_date')
  const end = query.get('data_end_date')
  if (!start && !end) return true
  if (!batch.data_start_date && !batch.data_end_date) return false
  return (
    (!start || !batch.data_end_date || batch.data_end_date >= start) &&
    (!end || !batch.data_start_date || batch.data_start_date <= end)
  )
}
function read(target: URL): unknown {
  const { batches, files, tasks } = state
  const [resource, id, child] = target.pathname.slice('/api/v1/ods/'.length).split('/')
  const q = target.searchParams
  function page<T>(list: T[]) {
    const page = Number(q.get('page') || 1),
      page_size = Number(q.get('page_size') || 20)
    return {
      page,
      page_size,
      total: list.length,
      items: list.slice((page - 1) * page_size, page * page_size),
    }
  }
  if (resource === 'import-batches') {
    if (child === 'files') return page(files.filter((f) => f.batch_id === id))
    if (id) return batches.find((b) => b.id === id)
    return page(
      batches.filter(
        (b) =>
          b.batch_no.includes(q.get('batch_no') || '') &&
          (b.batch_name ?? '').includes(q.get('batch_name') || '') &&
          (!q.has('status') || b.status === Number(q.get('status'))) &&
          (!q.has('institution_id') || b.institution_id === q.get('institution_id')) &&
          intersects(b, q) &&
          (!q.has('created_at_start') ||
            Date.parse(b.created_at) >= Date.parse(q.get('created_at_start')!)) &&
          (!q.has('created_at_end') ||
            Date.parse(b.created_at) < Date.parse(q.get('created_at_end')!)),
      ),
    )
  }
  if (resource === 'files' && !child) return files.find((f) => f.id === id)
  if (resource === 'files' && child === 'tasks') return page(tasks.filter((t) => t.file_id === id))
  if (resource === 'import-tasks') return tasks.find((t) => t.id === id)
  if (resource === 'summary') {
    const active = files.filter((f) => !f.voided_at)
    return {
      ...total(active),
      updated_at: now(),
      batch_count: batches.filter((b) => b.status !== 6).length,
      institution_count: new Set(active.map((f) => f.institution_id)).size,
      business_sheet_count: active.filter((f) => f.sheet_count).length * 2,
      warning_count: active.some((f) => f.id === '31') ? 1 : 0,
      running_task_count: active.filter((f) => f.status === 1).length,
      waiting_task_count: active.filter((f) => f.status === 0).length,
    } satisfies Schema['OdsSummary']
  }
  return seed(target)
}
export function mockRead(target: URL) {
  return structuredClone(read(target))
}
