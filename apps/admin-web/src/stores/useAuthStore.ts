import { ref, shallowRef } from 'vue'
import { defineStore } from 'pinia'
import { authApi, type Identity } from '@/api/auth'
import { RequestError } from '@/utils/request'
import { clearAvatar } from '@/layouts/avatar'

export const expiredNotice = '登录已失效，请重新登录。'
export const useAuthStore = defineStore('auth', () => {
  const user = shallowRef<Identity>()
  const ready = ref(false)
  const unavailable = ref(false)
  const notice = ref('')
  let pending: Promise<void> | undefined
  let timer: ReturnType<typeof setTimeout> | undefined
  let lifetime = new AbortController()

  function reset(reason = '') {
    lifetime.abort()
    lifetime = new AbortController()
    clearTimeout(timer)
    clearAvatar()
    user.value = undefined
    ready.value = true
    unavailable.value = false
    notice.value = reason
  }
  function expire() {
    reset(expiredNotice)
  }
  function checkTime() {
    clearTimeout(timer)
    if (!user.value) return
    const left = Date.parse(user.value.expires_at) - Date.now()
    if (left <= 0) expire()
    else timer = setTimeout(checkTime, Math.min(left, 8 * 3600000))
  }
  function accept(identity: Identity) {
    user.value = identity
    ready.value = true
    unavailable.value = false
    notice.value = ''
    checkTime()
  }
  async function restore() {
    if (ready.value) {
      checkTime()
      return
    }
    if (pending) return pending
    const { signal } = lifetime
    pending = authApi
      .current(signal)
      .then((identity) => {
        if (!signal.aborted) accept(identity)
      })
      .catch((error: unknown) => {
        if (signal.aborted) return
        if (error instanceof RequestError && error.status === 401) reset()
        else {
          unavailable.value = true
          ready.value = true
        }
      })
      .finally(() => {
        pending = undefined
      })
    return pending
  }
  async function authorized<T>(run: (csrf: string, signal: AbortSignal) => Promise<T>) {
    checkTime()
    const identity = user.value
    if (!identity) throw new RequestError('请重新登录', 'AUTH_UNAUTHORIZED', 401)
    const { signal } = lifetime
    try {
      const result = await run(identity.csrf_token, signal)
      if (user.value !== identity || signal.aborted)
        throw new RequestError('请求已取消', 'CANCELED')
      return result
    } catch (error) {
      if (
        user.value === identity &&
        error instanceof RequestError &&
        (error.status === 401 || error.code === 'ACCOUNT_CHANGED')
      )
        expire()
      throw error
    }
  }
  return { user, ready, unavailable, notice, restore, accept, reset, authorized, checkTime }
})
