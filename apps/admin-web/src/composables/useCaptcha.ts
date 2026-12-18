import { onMounted, onBeforeUnmount, ref, shallowRef } from 'vue'
import { type Captcha, explain } from '@/api/auth'
import { RequestError } from '@/utils/request'

export function useCaptcha(
  fetchImage: (signal: AbortSignal) => Promise<Captcha>,
  clear: () => void,
) {
  const image = shallowRef<Captcha>()
  const loading = ref(false)
  const issue = ref('')
  const locked = ref(false)
  const controller = new AbortController()
  const { signal } = controller
  let timer: ReturnType<typeof setTimeout>
  let expiry = 0
  function valid() {
    if (!image.value) return false
    if (Date.now() < expiry) return true
    image.value = undefined
    issue.value = '验证码已失效，请刷新'
    clear()
    return false
  }
  function limit(error: unknown) {
    if (!(error instanceof RequestError && error.status === 429 && error.retryAfter)) return false
    clearTimeout(timer)
    locked.value = true
    image.value = undefined
    issue.value = explain(error)
    timer = setTimeout(() => {
      locked.value = false
      issue.value = '请刷新验证码'
    }, error.retryAfter * 1000)
    return true
  }
  async function refresh() {
    if (loading.value || locked.value || signal.aborted) return
    loading.value = true
    clearTimeout(timer)
    issue.value = ''
    image.value = undefined
    clear()
    try {
      const data = await fetchImage(signal)
      if (signal.aborted) return
      image.value = data
      expiry = Date.now() + data.expires_in * 1000
      timer = setTimeout(valid, data.expires_in * 1000)
    } catch (error) {
      if (!signal.aborted && !limit(error)) issue.value = explain(error)
    } finally {
      loading.value = false
    }
  }
  onMounted(refresh)
  onBeforeUnmount(() => {
    controller.abort()
    clearTimeout(timer)
  })
  return { image, issue, loading, locked, refresh, limit, valid, signal }
}
