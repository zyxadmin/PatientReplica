import { onBeforeUnmount, ref } from 'vue'
import { RequestNotStarted, useAuthStore } from '@/stores/useAuthStore'
import { RequestError } from '@/utils/request'

// 列表、详情和下拉各自管理请求，登录生命周期由现有 Store 统一控制。
export function useAdminRead(notFound = '管理员不存在') {
  const auth = useAuthStore()
  const loading = ref(false)
  const error = ref('')
  let current: AbortController | undefined
  function cancel() {
    current?.abort()
    current = undefined
    loading.value = false
    error.value = ''
  }
  onBeforeUnmount(cancel)
  async function run<T>(fetchData: (signal: AbortSignal) => Promise<T>, apply: (data: T) => void) {
    cancel()
    const controller = new AbortController()
    current = controller
    loading.value = true
    try {
      const result = await auth.authorized((_, session) =>
        fetchData(AbortSignal.any([session, controller.signal])),
      )
      if (!controller.signal.aborted) apply(result)
    } catch (e) {
      if (controller.signal.aborted || !auth.user) return
      if (e instanceof RequestError) {
        // 仍有效的读取若在鉴权阶段未发出，显示错误并等待用户手动重试。
        if (e.code === 'CANCELED' && !(e instanceof RequestNotStarted)) return
        if (e.status === 404) error.value = notFound
        else if (e.status === 422) error.value = '查询条件无效，请检查输入格式'
        else error.value = e.message
      } else error.value = '请求失败，请重试'
    } finally {
      if (controller === current) loading.value = false
    }
  }
  return { loading, error, run, cancel }
}
