import { computed, onBeforeUnmount, onMounted, reactive, ref, shallowRef, watch } from 'vue'
import { useAuthStore } from '@/stores/useAuthStore'
import {
  getCount,
  getResults,
  loadOptions,
  type Options,
  type Results,
  type Count,
  type Submission,
  type Size,
} from '@/api/literature'
import { RequestError } from '@/utils/request'
import { emptyFilters, prepare } from './filters'

const errors: Record<string, string> = {
  QUERY_TOO_LONG: '查询条件过长，请减少检索词或筛选条件',
  SOURCE_BAD_RESPONSE: '来源响应无效或过大，请重试或减小每页条数',
  SOURCE_STATE_UNAVAILABLE: '限频服务暂不可用，请稍后重试',
  PAGINATION_UNAVAILABLE: '分页配置不可用，请联系管理员',
  SOURCE_EGRESS_DISABLED: '检索出口未确认，请联系管理员',
  SOURCE_TIMEOUT: '来源请求超时，请稍后重试',
  RETRACTION_CONFLICT: '来源包含已撤稿记录，请重新查询',
  SEARCH_INVALID: '请检查筛选条件与输入的公开医学短语',
  SOURCE_UNAVAILABLE: '来源暂不可用，请稍后重试',
  CONFIG_CHANGED: '来源或病种已变更，请核对接收方、检索词和条件后重新查询',
  SOURCE_DISABLED: '数据源已停用，请重新核对接收方和条件后再查询',
  CURSOR_INVALID: '分页已失效，请从首页重新查询',
}
export function useSearch() {
  const auth = useAuthStore()
  const options = shallowRef<Options>()
  const sourceId = ref('')
  const source = computed(() => options.value?.sources.find((s) => s.id === sourceId.value))
  const filters = reactive(emptyFilters())
  const disease = computed(() => options.value?.diseases.find((d) => d.id === filters.disease))
  const prepared = computed(() => prepare(filters, source.value, disease.value))
  const loading = ref(false),
    readError = ref(''),
    error = ref(''),
    busy = ref<'count' | 'list'>()
  const total = shallowRef<Count>(),
    page = shallowRef<Results>()
  const size = ref<Size>(20),
    position = ref(0),
    changed = ref(''),
    loop = ref(false),
    restart = ref(false)
  const now = ref(Date.now()),
    until = reactive(new Map<string, number>())
  const seconds = computed(() =>
    Math.max(0, Math.ceil(((until.get(sourceId.value) ?? 0) - now.value) / 1000)),
  )
  const blocked = computed(
    () => !auth.canSearchLiterature || !!busy.value || loading.value || seconds.value > 0,
  )
  const hasNext = computed(
    () => !!page.value?.items.length && !!page.value.next_cursor && !loop.value,
  )
  const lifetime = new AbortController()
  const timer = setInterval(() => {
    if (until.size) now.value = Date.now()
  }, 500)
  let active: AbortController | undefined
  let reading: AbortController | undefined
  let refreshReason = ''
  let submitted: Submission | undefined
  let trail: { start: string; fingerprint: string }[] = []
  function clearList() {
    page.value = undefined
    position.value = 0
    trail = []
    loop.value = false
    changed.value = ''
    restart.value = false
  }
  function invalidate() {
    active?.abort()
    active = undefined
    busy.value = undefined
    submitted = undefined
    total.value = undefined
    size.value = 20
    clearList()
    error.value = ''
  }
  watch([filters, sourceId], invalidate, { flush: 'sync', deep: true })
  function reset() {
    invalidate()
    Object.assign(filters, emptyFilters())
    sourceId.value = options.value?.sources.length === 1 ? options.value.sources[0]!.id : ''
  }
  async function refresh(reason = refreshReason) {
    if (!auth.canSearchLiterature || lifetime.signal.aborted) return
    // 连续写入各自触发新读取，只有最后一次读取可以更新选项和加载状态。
    reading?.abort()
    const action = new AbortController()
    reading = action
    refreshReason = reason
    loading.value = true
    readError.value = ''
    invalidate()
    options.value = undefined
    try {
      const next = await auth.authorized((_, session) =>
        loadOptions(AbortSignal.any([session, lifetime.signal, action.signal])),
      )
      if (lifetime.signal.aborted || reading !== action) return
      options.value = next
      // 旧提交与凭据已作废。保留可编辑的草稿，按新选项重新解析来源和病种。
      if (!source.value) sourceId.value = next.sources.length === 1 ? next.sources[0]!.id : ''
      if (!disease.value) filters.disease = ''
      const caps = source.value?.capabilities
      if (caps) {
        if (!caps.languages.includes('eng')) filters.english = false
        if (!caps.sources.includes('MED')) filters.med = false
        filters.publications = filters.publications.filter((t) =>
          caps.publication_types.includes(t),
        )
      }
      error.value = reason
      refreshReason = ''
    } catch {
      if (reading === action && !lifetime.signal.aborted)
        readError.value = '检索选项加载失败，请重试'
    } finally {
      if (reading === action) {
        reading = undefined
        loading.value = false
      }
    }
  }
  function setCount({
    source_id,
    source_version,
    disease_id,
    disease_version,
    host,
    queried_at,
    effective_query,
    hit_count,
  }: Count) {
    const old = total.value?.hit_count
    if (old !== undefined && old !== hit_count)
      changed.value = '命中数已从 ' + old + ' 变为 ' + hit_count
    total.value = {
      source_id,
      source_version,
      disease_id,
      disease_version,
      host,
      queried_at,
      effective_query,
      hit_count,
    }
  }
  async function perform(input: Submission, index?: number, capacity = size.value) {
    const action = new AbortController()
    active = action
    busy.value = index === undefined ? 'count' : 'list'
    error.value = ''
    const path = trail.slice(0, index)
    try {
      const data = await auth.authorized<Count | Results>((_, session) => {
        const signal = AbortSignal.any([session, action.signal, lifetime.signal])
        return index === undefined
          ? getCount(input, signal)
          : getResults(input, signal, capacity, path.at(-1)?.start)
      })
      if (active !== action || action.signal.aborted) return
      submitted = input
      setCount(data)
      if (index !== undefined && 'items' in data) {
        size.value = capacity
        position.value = index
        trail = path
        loop.value =
          data.cursor_repeated || path.some((t) => t.fingerprint === data.cursor_fingerprint)
        restart.value = false
        page.value = data
      }
    } catch (e) {
      if (active !== action || action.signal.aborted) return
      const err = e instanceof RequestError ? e : undefined
      const code = err?.code ?? ''
      const message = errors[code] ?? err?.message ?? '查询失败，请稍后重试'
      if (code === 'CONFIG_CHANGED' || code === 'SOURCE_DISABLED') {
        await refresh(message)
        return
      }
      if (err?.status === 429) {
        now.value = Date.now()
        until.set(input.query.source_id, now.value + (err.retryAfter ?? 30) * 1000)
      } else if (code === 'CURSOR_INVALID') {
        clearList()
        restart.value = true
      } else if (code === 'RETRACTION_CONFLICT' || err?.status === 403) {
        invalidate()
      }
      error.value = err?.status === 429 ? '' : message
    } finally {
      if (active === action) {
        active = undefined
        busy.value = undefined
      }
    }
  }
  function count() {
    const input = prepared.value.input
    if (blocked.value || !input) return
    invalidate()
    void perform(input)
  }
  function list(index = 0, capacity = size.value) {
    if (
      blocked.value ||
      !submitted ||
      index < 0 ||
      index > position.value + 1 ||
      !source.value?.capabilities.page_sizes.includes(capacity)
    )
      return
    const current = page.value
    if (index > position.value) {
      if (!hasNext.value || !current?.next_cursor || !current.cursor_fingerprint) return
      trail = trail.slice(0, position.value)
      trail.push({ start: current.next_cursor, fingerprint: current.cursor_fingerprint })
    }
    if (capacity !== size.value) {
      clearList()
      size.value = capacity
      index = 0
    }
    void perform(submitted, index, capacity)
  }
  onMounted(() => refresh())
  onBeforeUnmount(() => {
    lifetime.abort()
    reading?.abort()
    clearInterval(timer)
    invalidate()
  })
  return {
    filters,
    disease,
    prepared,
    options,
    sourceId,
    source,
    readError,
    loading,
    busy,
    blocked,
    seconds,
    error,
    refresh,
    reset,
    total,
    page,
    position,
    size,
    loop,
    restart,
    changed,
    hasNext,
    count,
    list,
  }
}
