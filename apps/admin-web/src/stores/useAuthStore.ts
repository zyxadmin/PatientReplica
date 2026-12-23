import { computed, ref, shallowRef } from 'vue'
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

  const grants = shallowRef<Awaited<ReturnType<typeof authApi.permissions>>>()
  const accessFailed = ref(false)
  const isAdmin = computed(() => grants.value?.is_admin === true)
  function allows(code: string) {
    return isAdmin.value || grants.value?.permissions.includes(code) === true
  }
  const canReadInstitutions = computed(() => allows('medical_institutions.view'))
  const canCreateInstitutions = computed(() => allows('medical_institutions.create'))
  const canVisitInstitutions = computed(
    () => canReadInstitutions.value || canCreateInstitutions.value,
  )
  const canUpdateInstitutions = computed(
    () => canReadInstitutions.value && allows('medical_institutions.update'),
  )
  const canChangeInstitutionStatus = computed(
    () => canReadInstitutions.value && allows('medical_institutions.change_status'),
  )
  const canViewOds = computed(() => allows('ods.view'))
  const canReadRecords = computed(() => canViewOds.value && allows('ods.view_records'))
  const canUpload = computed(() => canViewOds.value && allows('ods.upload'))
  const canReprocess = computed(() => canViewOds.value && allows('ods.reprocess'))
  const canVoid = computed(() => canViewOds.value && allows('ods.void'))
  const landing = computed(() =>
    isAdmin.value
      ? 'operation-logs'
      : canVisitInstitutions.value
        ? 'medical-institutions'
        : canViewOds.value
          ? 'ods'
          : 'access',
  )
  let checking: Promise<void> | undefined
  function refreshPermissions() {
    if (!user.value) return Promise.resolve()
    if (checking) return checking
    const { signal } = lifetime
    checking = authApi
      .permissions(signal)
      .then((value) => {
        if (signal.aborted) return
        grants.value = value
        accessFailed.value = false
      })
      .catch((error: unknown) => {
        if (signal.aborted) return
        if (
          error instanceof RequestError &&
          error.status === 401 &&
          error.code === 'AUTH_UNAUTHORIZED'
        )
          return expire()
        grants.value = undefined
        accessFailed.value = true
      })
      .finally(() => {
        if (!signal.aborted) checking = undefined
      })
    return checking
  }
  function clearAccess() {
    lifetime.abort()
    lifetime = new AbortController()
    checking = undefined
    grants.value = undefined
    accessFailed.value = false
  }
  function reset(reason = '') {
    clearAccess()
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
    clearAccess()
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
    // 同一批并发请求只触发一次权限刷新。迟到的拒绝不覆盖新快照，也不重放业务请求。
    const snapshot = grants.value
    try {
      const result = await run(identity.csrf_token, signal)
      if (user.value !== identity || signal.aborted)
        throw new RequestError('请求已取消', 'CANCELED')
      return result
    } catch (error) {
      if (user.value === identity && !signal.aborted && error instanceof RequestError) {
        if (
          (error.status === 401 && error.code === 'AUTH_UNAUTHORIZED') ||
          error.code === 'ACCOUNT_CHANGED'
        )
          expire()
        else if (
          error.status === 403 &&
          error.code === 'AUTH_FORBIDDEN' &&
          snapshot === grants.value
        )
          await refreshPermissions()
      }
      throw error
    }
  }
  return {
    grants,
    accessFailed,
    isAdmin,
    canReadInstitutions,
    canCreateInstitutions,
    canVisitInstitutions,
    canUpdateInstitutions,
    canChangeInstitutionStatus,
    canViewOds,
    canReadRecords,
    canUpload,
    canReprocess,
    canVoid,
    landing,
    refreshPermissions,
    user,
    ready,
    unavailable,
    notice,
    restore,
    accept,
    reset,
    expire,
    authorized,
    checkTime,
  }
})
