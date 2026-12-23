import { ref, onBeforeUnmount } from 'vue'
import { useAuthStore } from '@/stores/useAuthStore'
import { RequestError } from '@/utils/request'
import type { Session } from '@/api/ods/write'
export function useWrite() {
  const auth = useAuthStore()
  const controller = new AbortController()
  const busy = ref(false),
    error = ref(''),
    unknown = ref(false)
  onBeforeUnmount(() => controller.abort())
  function clear() {
    error.value = ''
    unknown.value = false
  }
  async function submit<T>(send: (s: Session) => Promise<T>, failed?: (e: unknown) => void) {
    if (busy.value) return
    clear()
    busy.value = true
    try {
      const result = await auth.authorized((csrf, lifetime) =>
        send({ csrf, lifetime, signal: AbortSignal.any([lifetime, controller.signal]) }),
      )
      if (!controller.signal.aborted) return result
    } catch (e) {
      const err = e instanceof RequestError ? e : null
      if (!auth.user || controller.signal.aborted) {
        // 权限刷新可能先卸载组件。明确拒绝的写入不应继续占用会话内的待核对标记。
        if (err?.status === 403) failed?.(err)
        return
      }
      const status = err?.status
      let message: string
      if (status === 503 && err?.code === 'ODS_NOT_READY')
        message = '原始数据服务尚未就绪，本次未受理'
      else if (status === 403) message = err?.message ?? '没有操作权限'
      else if (status === 409) message = '当前状态冲突，请核实后刷新'
      else if (status === 422) message = '请求参数无效，请检查填写内容'
      else if (status === 413) message = '文件大小或数量超出限制'
      else if (status === 404) message = '记录已不可用，请刷新'
      else if (status === 429) message = '操作过于频繁，请稍后再试'
      else {
        unknown.value = true
        message = '提交结果未知，请先核实批次或任务记录，避免重复提交'
      }
      error.value = message + (err?.requestId ? ' · 请求号 ' + err.requestId : '')
      failed?.(e)
    } finally {
      busy.value = false
    }
  }
  return { busy, error, unknown, clear, submit }
}
