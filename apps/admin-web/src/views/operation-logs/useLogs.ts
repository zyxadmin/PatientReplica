import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import {
  getDefinitions,
  getSummary,
  listLogs,
  type LogPage,
  type LogSummary,
  type Definition,
  type LogFilters,
} from '@/api/operationLogs'
import { useAdminRead } from '@/composables/useAdminRead'
import { labels } from './query'

export const defaultPageSize = 10

export function useLogs() {
  const list = useAdminRead('操作日志不可用')
  const overview = useAdminRead('操作统计不可用')
  const dictionary = useAdminRead('操作定义不可用')
  const definitions = ref<Definition[]>([])
  const names = computed(() => labels(definitions.value))
  const filters = ref<LogFilters>({})
  const filtered = computed(() => Object.values(filters.value).some((v) => v != null))
  const page = ref(1)
  const pageSize = ref(defaultPageSize)
  const result = ref<LogPage>()
  const pages = computed(() => Math.max(1, Math.ceil((result.value?.total ?? 0) / pageSize.value)))
  const summary = ref<LogSummary>()
  const summaryEmpty = ref(false)
  const requestedAt = ref<string>()
  let snapshot: string | null = null
  let overviewSnapshot: string | null = null
  let refreshVersion = 0

  function loadDefinitions() {
    return dictionary.run(getDefinitions, (defs) => {
      definitions.value = defs
    })
  }
  function loadSummary() {
    return overview.run(
      async (signal) => {
        // 时间和结果一同提交，取消、失败或被取代的请求不会推进卡片时间。
        const started = new Date().toISOString()
        const data = await getSummary(overviewSnapshot, signal)
        return { started, data }
      },
      ({ started, data }) => {
        summary.value = data
        requestedAt.value = started
        summaryEmpty.value = false
      },
    )
  }
  function refreshSummary() {
    if (overview.loading.value) return
    overviewSnapshot = null
    return loadSummary()
  }
  function load(n: number) {
    page.value = n
    const params = { ...filters.value, page: n, page_size: pageSize.value, snapshot_id: snapshot }
    return list.run(
      (signal) => listLogs(params, signal),
      (data) => {
        snapshot ??= data.snapshot_id
        if (!data.items.length && n > 1 && (n - 1) * pageSize.value >= data.total) {
          void load(Math.max(1, Math.ceil(data.total / pageSize.value)))
          return
        }
        result.value = data
      },
    )
  }
  function query(next: LogFilters) {
    filters.value = next
    snapshot = null
    return load(1)
  }
  async function refresh() {
    const version = ++refreshVersion
    overview.cancel()
    summary.value = undefined
    requestedAt.value = undefined
    summaryEmpty.value = false
    void loadDefinitions()
    const global = !filtered.value
    const first = query(filters.value)
    // 只有未筛选列表的上限可用于全局汇总。用户中途查询时，汇总仍独立加载。
    if (global) await first
    if (version !== refreshVersion) return
    const paired = global && !filtered.value && !list.error.value && !list.loading.value
    // 空快照无法限定汇总上限，不再用无上限的请求引入后到的日志。
    if (paired && result.value?.total === 0) {
      summaryEmpty.value = true
      return
    }
    overviewSnapshot = paired ? snapshot : null
    void loadSummary()
  }
  onBeforeUnmount(() => {
    refreshVersion++
  })
  onMounted(refresh)
  return {
    page,
    pageSize,
    pages,
    result,
    filtered,
    summary,
    names,
    definitions,
    load,
    query,
    refresh,
    loadDefinitions,
    loadSummary,
    loading: list.loading,
    error: list.error,
    summaryEmpty,
    requestedAt,
    refreshSummary,
    summaryLoading: overview.loading,
    summaryError: overview.error,
    definitionError: dictionary.error,
    definitionsLoading: dictionary.loading,
  }
}
