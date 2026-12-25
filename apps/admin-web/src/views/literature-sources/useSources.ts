import { ref, onBeforeUnmount, onMounted, shallowRef } from 'vue'
import {
  listSources,
  testSource,
  updateSource,
  type Source,
  type Changes,
} from '@/api/literatureSources'
import { RequestNotStarted, useAuthStore } from '@/stores/useAuthStore'
import { RequestError } from '@/utils/request'
import { canEnable, endpoint, explain } from './source'

type Action =
  { kind: 'edit'; config: Changes } | { kind: 'status'; enabled: boolean } | { kind: 'test' }

// 确定发生在写入前的业务拒绝可以保留草稿。网关和未知服务错误不能证明写入已回滚。
function uncertainWrite(error?: RequestError) {
  if (!error?.status || error.code === 'INVALID_RESPONSE' || error.status === 408) return true
  if (error.status < 500) return false
  if (error.status === 504 && error.code === 'SOURCE_TIMEOUT') return false
  return !(
    error.status === 503 &&
    ['SOURCE_EGRESS_DISABLED', 'SOURCE_STATE_UNAVAILABLE'].includes(error.code)
  )
}

export function useSources() {
  const auth = useAuthStore()
  const lifetime = new AbortController()
  const signalFor = (session: AbortSignal) => AbortSignal.any([session, lifetime.signal])
  const items = shallowRef<Source[]>([])
  const loading = ref(false)
  const readError = ref('')
  const notice = ref('')
  const feedback = ref('')
  const busy = ref<Action['kind']>()
  const editing = shallowRef<Source>()
  const comparison = ref('')
  const editError = ref('')
  const now = ref(Date.now())
  const cooldown = ref<Record<string, number>>({})
  const timer = setInterval(() => {
    now.value = Date.now()
  }, 500)
  onBeforeUnmount(() => {
    clearInterval(timer)
    lifetime.abort()
  })

  function remaining(source: Source) {
    return Math.max(0, Math.ceil(((cooldown.value[source.id] ?? 0) - now.value) / 1000))
  }
  function replace(saved: Source) {
    items.value = items.value.map((item) => (item.id === saved.id ? saved : item))
  }

  async function load() {
    if (!auth.canViewSources || loading.value || busy.value) return
    loading.value = true
    readError.value = ''
    try {
      const list = await auth.authorized((_, session) => listSources(signalFor(session)))
      if (lifetime.signal.aborted) return
      now.value = Date.now()
      items.value = list
    } catch (error) {
      if (lifetime.signal.aborted || !auth.user) return
      items.value = []
      readError.value = '读取数据源失败。' + explain(error)
    } finally {
      loading.value = false
    }
  }
  onMounted(load)

  function edit(item?: Source) {
    editing.value = item
    comparison.value = ''
    editError.value = ''
  }

  async function perform(item: Source, action: Action) {
    if (busy.value || loading.value || readError.value || !items.value.includes(item)) return
    if (action.kind === 'edit') {
      if (
        editing.value !== item ||
        comparison.value ||
        !auth.canEditSources ||
        (action.config.api_base_url !== undefined && !auth.canChangeSourceApi)
      )
        return
    } else {
      if (editing.value) return
      if (
        action.kind === 'test' &&
        (!auth.canTestSources || remaining(item) || !endpoint(item.config.api_base_url))
      )
        return
      if (
        action.kind === 'status' &&
        (!auth.canChangeSourceStatus || (action.enabled && !canEnable(item, Date.now())))
      )
        return
    }
    busy.value = action.kind
    feedback.value = ''
    notice.value = ''
    editError.value = ''
    let reread = false
    try {
      if (action.kind === 'test') {
        replace({ ...item, test_state: 'pending', last_test: null })
        const result = await auth.authorized((csrf, session) =>
          testSource(item, csrf, signalFor(session)),
        )
        if (lifetime.signal.aborted) return
        now.value = Date.now()
        replace({ ...item, test_state: result.success ? 'success' : 'failed', last_test: result })
      } else {
        const change =
          action.kind === 'edit' ? { config: action.config } : { enabled: action.enabled }
        const saved = await auth.authorized((csrf, session) =>
          updateSource(item, change, csrf, signalFor(session)),
        )
        if (lifetime.signal.aborted) return
        replace(saved)
        if (action.kind === 'edit') {
          edit()
          feedback.value = action.config.api_base_url
            ? '已保存新地址并停用。请重新测试后手动启用。'
            : '已保存数据源配置。'
        } else feedback.value = saved.enabled ? '已启用数据源。' : '已停用数据源。'
      }
    } catch (error) {
      if (lifetime.signal.aborted || !auth.user) return
      const failure = error instanceof RequestError ? error : undefined
      if (action.kind === 'test') {
        // 限频可能在创建记录前拒绝，也可能是上游返回。只有重读才能确定最近一次测试。
        replace({ ...item, test_state: 'unavailable', last_test: null })
        reread = failure?.status !== 401 && failure?.status !== 403
        if (failure?.status === 429) {
          now.value = Date.now()
          cooldown.value[item.id] = now.value + (failure.retryAfter ?? 30) * 1000
          notice.value = '本次连接测试请求受限。'
        } else notice.value = '本次测试请求未成功。' + explain(error)
        return
      }
      const uncertain = !(failure instanceof RequestNotStarted) && uncertainWrite(failure)
      reread = uncertain || failure?.status === 409 || failure?.status === 404
      if (reread) replace({ ...item, test_state: 'unavailable', last_test: null })
      const message = uncertain ? '无法确认操作结果，请核对最新配置。' : explain(error)
      if (action.kind === 'edit') {
        if (reread) comparison.value = message
        else editError.value = message
      } else notice.value = message
    } finally {
      busy.value = undefined
      // 重读始终独立于原操作，失败后只能重试 GET，不能重放旧版本的写请求。
      if (reread && !lifetime.signal.aborted) {
        await load()
        if (action.kind === 'test' && readError.value) {
          readError.value = '无法核对最近测试，测试记录不可用。' + readError.value
        }
      }
    }
  }

  return {
    items,
    loading,
    readError,
    notice,
    feedback,
    busy,
    editing,
    comparison,
    editError,
    now,
    remaining,
    load,
    edit,
    perform,
  }
}
