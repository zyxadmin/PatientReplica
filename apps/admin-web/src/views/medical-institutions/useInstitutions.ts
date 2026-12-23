import { useAuthStore } from '@/stores/useAuthStore'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter, type LocationQuery } from 'vue-router'
import {
  listInstitutions,
  validCode,
  type InstitutionPage,
  type InstitutionQuery,
} from '@/api/medicalInstitutions'
import { useAdminRead } from '@/composables/useAdminRead'
import { types, grades } from './institution'

export const sizes = [10, 20, 50, 100]
function parseFilters(query: LocationQuery) {
  function text(value: unknown, max: number) {
    return typeof value === 'string' && value.trim().length <= max ? value.trim() : ''
  }
  function choice<T extends number>(value: unknown, options: Record<T, string>): T | undefined {
    if (typeof value === 'string' && Object.hasOwn(options, value)) return Number(value) as T
  }
  return {
    institution_code: validCode(query.institution_code) ? text(query.institution_code, 8) : '',
    institution_name: text(query.institution_name, 128),
    institution_type: choice(query.institution_type, types),
    hospital_grade: choice(query.hospital_grade, grades),
    province: text(query.province, 32),
    city: text(query.city, 32),
    status: choice(query.status, { 0: '停用', 1: '启用' }),
  }
}

export function useInstitutions() {
  const auth = useAuthStore()
  const route = useRoute(),
    router = useRouter()
  const filters = computed(() => parseFilters(route.query))
  const draft = ref({ ...filters.value })
  const expanded = ref(false)
  const invalid = ref('')
  const advancedCount = computed(
    () =>
      [
        draft.value.institution_type,
        draft.value.hospital_grade,
        draft.value.province.trim() || draft.value.city.trim(),
        draft.value.status != null,
      ].filter(Boolean).length,
  )
  const filtered = computed(() => Object.values(filters.value).some((v) => v != null && v !== ''))
  const page = computed(() => {
    const n = Number(route.query.page)
    return typeof route.query.page === 'string' && Number.isSafeInteger(n) && n > 0 ? n : 1
  })
  const size = computed(() =>
    typeof route.query.page_size === 'string' && sizes.includes(Number(route.query.page_size))
      ? Number(route.query.page_size)
      : 20,
  )
  const result = ref<InstitutionPage>()
  const pages = computed(() => Math.max(1, Math.ceil((result.value?.total ?? 0) / size.value)))
  const { loading, error, run } = useAdminRead('未找到医疗机构服务')
  function load() {
    if (!auth.canReadInstitutions) return
    const params: InstitutionQuery = { ...filters.value, page: page.value, page_size: size.value }
    void run(
      (signal) => listInstitutions(params, signal),
      (data) => {
        const last = Math.max(1, Math.ceil(data.total / data.page_size))
        if (data.page > last) navigate(last)
        else result.value = data
      },
    )
  }
  function navigate(n: number, count = size.value, criteria = filters.value) {
    const query: Record<string, string> = {}
    for (const [key, value] of Object.entries(criteria)) {
      if (value != null && String(value).trim()) query[key] = String(value).trim()
    }
    if (n !== 1) query.page = String(n)
    if (count !== 20) query.page_size = String(count)
    if (router.resolve({ query }).fullPath === route.fullPath) load()
    else void router.replace({ query })
  }
  function search() {
    const code = draft.value.institution_code.trim()
    invalid.value = code && !validCode(code) ? '请输入 MI 加六位数字的机构编码，如 MI000001' : ''
    if (!invalid.value) navigate(1, size.value, draft.value)
  }
  function reset() {
    invalid.value = ''
    draft.value = parseFilters({})
    navigate(1, 20, draft.value)
  }
  watch(
    filters,
    (current, previous) => {
      if (!previous || JSON.stringify(current) !== JSON.stringify(previous)) {
        draft.value = { ...current }
        expanded.value = !!advancedCount.value
      }
      load()
    },
    { immediate: true },
  )
  return {
    draft,
    expanded,
    invalid,
    advancedCount,
    filtered,
    page,
    size,
    result,
    pages,
    loading,
    error,
    load,
    navigate,
    search,
    reset,
  }
}
