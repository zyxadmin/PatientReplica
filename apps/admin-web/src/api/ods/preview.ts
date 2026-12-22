/** 显式开发模式。仅保存虚构元数据和摘要，默认受理后保持等待。 */
import { institutions, mockRead as seed } from './sample'
import { batchDetail, fileDetail, issue, task, type Schema } from './validate'
import { acceptsUpload, Refusal, type Session, type Upload, type VoidScope } from './write'
import { previewVoid } from './availability'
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
function enqueue(f: FileData) {
  const t: Task = {
    id: next(),
    file_id: f.id,
    created_at: now(),
    task_type: 0,
    parent_task_id: null,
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
  // 单独开启作废演示时，上传返回后可直接演练作废与重传，不解析表格。
  if (previewVoid) {
    t.status = f.status = 5
    t.started_at = t.finished_at = t.created_at
    t.scan_complete = f.scan_complete = true
    t.total_rows = 0
    t.progress_percent = 100
    f.latest_task_id = t.id
    f.action_block_reason = 'NO_ACTION'
  }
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
    result.files.push({ index, result: 'ACCEPTED', file_id: f.id, task_id: enqueue(f).id })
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
    status: previewVoid ? 5 : 0,
    file_count: result.accepted_count,
    total_rows: 0,
    failed_rows: 0,
    success_rows: 0,
  })
  receipts.set(key, result)
  return result
}
export function voidPreview(scope: VoidScope, id: string, reason: string, s: Session) {
  if (!previewVoid) throw new RequestError('作废暂未开放', 'ODS_NOT_READY', 503)
  const { batches, files } = session(s)
  const single = scope === 'file' ? files.find((f) => f.id === id) : undefined
  const batch = batches.find((b) => b.id === (scope === 'file' ? single?.batch_id : id))
  if (!batch) throw new RequestError('记录不可用', 'ODS_NOT_FOUND', 404)
  const current = files.filter((f) => f.batch_id === batch.id && !f.voided_at)
  const targets = single ? current.filter((f) => f === single) : current
  if (!targets.length) throw new RequestError('文件已作废', 'ODS_ALREADY_VOIDED', 409)
  if (targets.some((f) => f.status === 0 || f.status === 1))
    throw new RequestError('有活动任务', 'ODS_ACTIVE_TASK', 409)
  const time = now()
  for (const f of targets) {
    f.voided_at = f.updated_at = time
    f.void_reason = reason
    f.voided_by = '模拟管理员'
    f.recommended_action = null
    f.action_block_reason = 'VOIDED'
  }
  const remaining = current.filter((f) => !f.voided_at)
  Object.assign(batch, total(remaining))
  batch.updated_at = time
  // 预置批次最多两份文件，新建演示批次中的所有文件都处于无数据终态。
  batch.status = remaining[0]?.status ?? 6
  return structuredClone(single ?? batch)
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
  if (previewVoid && resource === 'import-errors') {
    // 列表与详情保留原异常的解决状态，仅收回已作废文件的重试资格。
    const data = seed(target)
    const history = (row: unknown) =>
      issue(row) && files.some((f) => f.id === row.file_id && f.voided_at)
        ? { ...row, retryable: false }
        : row
    return 'items' in data ? { ...data, items: data.items.map(history) } : history(data)
  }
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
