<script setup lang="ts">
import { computed, ref, onMounted } from 'vue'
import { ElSelect, ElOption, ElButton, ElIcon } from 'element-plus'
import { OfficeBuilding, Search } from '@element-plus/icons-vue'
import 'element-plus/es/components/select/style/css'
import { listInstitutions, type InstitutionRow } from '@/api/medicalInstitutions'
import { mockMode } from '@/api/ods'
import { useRead } from './read'
const model = defineModel<string | null>()
const props = defineProps<{ enabledOnly?: boolean; disabled?: boolean }>()
type Item = Pick<InstitutionRow, 'id' | 'institution_name'>
const items = ref<Item[]>([])
const { data, loading, error, run } = useRead<{ items: Item[]; total: number }>()
const term = ref(''),
  page = ref(1)
const showAll = computed(() => !props.enabledOnly && !term.value && items.value.length > 0)
async function search(text: string, n = 1) {
  term.value = text
  if (n === 1) items.value = []
  await run(async (signal) => {
    if (import.meta.env.DEV && mockMode) {
      const { institutions } = await import('@/api/ods/sample')
      const matches = institutions.filter((a) => a.institution_name.includes(text))
      return { items: matches, total: matches.length }
    }
    const result = await listInstitutions(
      {
        institution_name: text.trim() || undefined,
        page: n,
        page_size: 20,
        status: props.enabledOnly ? 1 : undefined,
      },
      signal,
    )
    if (props.enabledOnly && result.items.some((item) => item.status !== 1)) throw new Error()
    return result
  })
  if (data.value) {
    items.value = [...(n === 1 ? [] : items.value), ...data.value.items]
    page.value = n
  }
}
onMounted(() => search(''))
</script>
<template>
  <div class="institution-picker">
    <ElSelect
      :model-value="model ?? (showAll ? '' : undefined)"
      :empty-values="[null, undefined]"
      @update:model-value="model = $event || undefined"
      aria-label="医疗机构"
      :clearable="!!model"
      filterable
      fit-input-width
      remote
      remote-show-suffix
      popper-class="institution-options"
      :remote-method="search"
      :loading="loading"
      :disabled="disabled"
      :placeholder="enabledOnly ? '请选择已启用机构' : '全部机构'"
      no-data-text="未找到医疗机构"
      @visible-change="
        (v) => {
          if (v && term) search('')
        }
      "
    >
      <template #prefix>
        <ElIcon aria-hidden="true"><Search /></ElIcon>
      </template>
      <ElOption v-if="showAll" value="" label="全部机构" />
      <ElOption v-for="i in items" :key="i.id" :value="i.id" :label="i.institution_name">
        <ElIcon aria-hidden="true"><OfficeBuilding /></ElIcon>
        <span>{{ i.institution_name }}</span>
      </ElOption>
      <template v-if="data && items.length < data.total" #footer
        ><ElButton link type="primary" @click="search(term, page + 1)"
          >加载更多机构</ElButton
        ></template
      ></ElSelect
    >
    <div v-if="error" role="alert">
      {{ error }}<ElButton link type="primary" @click="search(term)">重试</ElButton>
    </div>
  </div>
</template>
