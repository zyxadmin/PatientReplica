import { shallowReactive } from 'vue'
import type { Identity } from '@/api/auth'
import { getBatch, getFile, listFiles, type Schema } from '@/api/ods'
import type { VoidResult } from '@/api/ods/write'
import { active } from './tracking'
import { pendingFor } from './reimport'

type FileRow = Schema['FileRow']
export const isFile = (item: VoidResult): item is Schema['FileDetail'] => 'batch_id' in item
export const voided = (item: VoidResult) =>
  isFile(item) ? !!item.voided_at || item.action_block_reason === 'VOIDED' : item.status === 6
export const hasTask = (item: VoidResult) =>
  active(item.status) || (isFile(item) && item.action_block_reason === 'ACTIVE_TASK')
const batchId = (item: VoidResult) => (isFile(item) ? item.batch_id : item.id)
const key = (item: VoidResult) => (isFile(item) ? item.batch_id + '/' + item.id : item.id)

// 只保存当前身份的对象编号和处置状态。导航取消写入也不能视为未生效。
const sessions = new WeakMap<Identity, Map<string, 'pending' | 'done'>>()
export function voidState(user: Identity) {
  let state = sessions.get(user)
  if (!state) {
    state = shallowReactive(new Map())
    sessions.set(user, state)
  }
  const marks = state
  const tasks = pendingFor(user)
  function conflict(item: VoidResult) {
    if (isFile(item)) return tasks.has(item.id) || marks.has(item.batch_id) || marks.has(key(item))
    for (const task of tasks.values()) if (task.batchId === item.id) return true
    for (const [k, v] of marks) if (v === 'pending' && k.startsWith(item.id + '/')) return true
    return marks.has(item.id)
  }
  return {
    conflict,
    pending: (item: VoidResult) => marks.get(key(item)) === 'pending',
    start: (item: VoidResult) => marks.set(key(item), 'pending'),
    done: (item: VoidResult) => marks.set(key(item), 'done'),
    release: (item: VoidResult) => marks.delete(key(item)),
    confirmed: (batch: string, file?: string) =>
      marks.get(batch) === 'done' || (!!file && marks.get(batch + '/' + file) === 'done'),
  }
}

async function allFiles(id: string, signal: AbortSignal) {
  const files = new Map<string, FileRow>()
  let total: number | undefined
  for (let page = 1; ; page++) {
    const result = await listFiles(id, { page, page_size: 100 }, signal)
    total ??= result.total
    if (result.total !== total || result.items.length !== Math.min(100, total - files.size))
      throw Error()
    for (const row of result.items) {
      if (files.has(row.id)) throw Error()
      files.set(row.id, row)
    }
    if (files.size === total) return files
  }
}

export async function inspect(item: VoidResult, signal: AbortSignal, reconcile = false) {
  const single = isFile(item)
  const [detail, files] = await Promise.all([
    single ? getFile(item.id, signal) : getBatch(item.id, signal),
    single && !reconcile ? undefined : allFiles(batchId(item), signal),
  ])
  if (batchId(detail) !== batchId(item) || item.institution_id !== detail.institution_id)
    throw Error()
  if (isFile(detail)) {
    const row = files?.get(item.id)
    if (files && (!row || row.voided_at !== detail.voided_at || row.status !== detail.status))
      throw Error()
    return { detail, targets: [detail], blocked: hasTask(detail) }
  }
  const targets = [...files!.values()].filter((row) => !row.voided_at)
  if (detail.file_count !== targets.length || (detail.status === 6) !== (targets.length === 0))
    throw Error()
  return { detail, targets, blocked: hasTask(detail) || targets.some((row) => active(row.status)) }
}
export type Snapshot = Awaited<ReturnType<typeof inspect>>
export function sameScope(before: Snapshot, current: Snapshot) {
  const a = before.detail,
    b = current.detail
  if (
    a.id !== b.id ||
    a.updated_at !== b.updated_at ||
    a.status !== b.status ||
    before.targets.length !== current.targets.length
  )
    return false
  if (isFile(a))
    return (
      isFile(b) &&
      a.file_hash === b.file_hash &&
      a.latest_task_id === b.latest_task_id &&
      a.file_name === b.file_name
    )
  const targets = new Map(current.targets.map((row) => [row.id, row]))
  return before.targets.every((row) => {
    const match = targets.get(row.id)
    return match?.status === row.status && match.file_name === row.file_name
  })
}
