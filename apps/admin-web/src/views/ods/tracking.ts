import { onBeforeUnmount, ref, type InjectionKey } from 'vue'
import { getTask, mockMode, type Schema } from '@/api/ods'
import { dateTime, useRead } from './read'
type Task = Schema['ImportTask']

export function active(status: number) {
  return status === 0 || status === 1
}
export function taskHint(t: Task) {
  if (mockMode && active(t.status)) return '开发预览仅展示模拟进度。'
  if (t.status === 0) {
    if (!t.next_dispatch_at) return '任务正在等待处理，无需重复提交。'
    return '下次检查时间 ' + dateTime(t.next_dispatch_at) + '（北京）。无需重复提交。'
  }
  if (t.status === 1) return '正在导入，进度自动更新，无需重复提交。'
  if (t.dispatch_error_code === 'WAITING_TIMEOUT')
    return '等待超时，任务未启动。请查看文件处理建议。'
  if (t.dispatch_error_code === 'DISPATCH_EXHAUSTED')
    return '多次尝试仍未能启动。请查看文件处理建议。'
  if (t.status === 3 || t.status === 4) return '请查看本次导入异常和文件处理建议。'
  return ''
}

// 请求完成后再安排下一次。隐藏时暂停，重新可见时只补查一次。
export function usePoll(check: () => void) {
  let timer: number | undefined
  let pending = false
  function stop() {
    window.clearTimeout(timer)
    pending = false
  }
  function schedule(ms: number) {
    stop()
    if (mockMode) return
    pending = true
    if (!document.hidden) timer = window.setTimeout(tick, ms)
  }
  function tick() {
    if (!pending || document.hidden) return
    stop()
    check()
  }
  function visibility() {
    if (document.hidden) window.clearTimeout(timer)
    else tick()
  }
  document.addEventListener('visibilitychange', visibility)
  onBeforeUnmount(() => {
    stop()
    document.removeEventListener('visibilitychange', visibility)
  })
  return { schedule, stop }
}

export function useTracker(finished: (task: Task, wasActive: boolean) => void) {
  const { data, error, loading, run, clear } = useRead<Task>()
  const id = ref('')
  const inDialog = ref(false)
  let file = ''
  const poll = usePoll(load)
  async function load() {
    poll.stop()
    const wasActive = !!data.value && active(data.value.status)
    const result = await run(async (s) => {
      const t = await getTask(id.value, s)
      if (t.file_id !== file) throw new Error()
      return t
    }, true)
    if (!result || data.value !== result) return
    if (!active(result.status)) {
      finished(result, wasActive)
      return
    }
    const wait =
      result.status === 0 && result.next_dispatch_at
        ? Date.parse(result.next_dispatch_at) - Date.now()
        : 0
    poll.schedule(Math.max(5000, Math.min(wait, 60000)))
  }
  function stop() {
    poll.stop()
    clear()
    id.value = ''
  }
  // 历史页可能先读到终态。取消同一任务的旧查询，防止迟到响应恢复轮询。
  function settle(task: Task) {
    if (
      task.id !== id.value ||
      task.file_id !== file ||
      active(task.status) ||
      (data.value && !active(data.value.status))
    )
      return
    poll.stop()
    clear()
    data.value = task
    finished(task, true)
  }
  function follow(fileId: string, taskId: string, seed?: Task) {
    stop()
    file = fileId
    id.value = taskId
    data.value = seed
    void load()
  }
  return { data, error, loading, id, follow, stop, load, inDialog, settle }
}
export const fileTracker: InjectionKey<ReturnType<typeof useTracker>> = Symbol('fileTracker')
