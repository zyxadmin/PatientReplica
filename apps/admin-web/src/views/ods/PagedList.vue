<script setup lang="ts" generic="T">
import { ref, watch } from 'vue'
import { ElButton } from 'element-plus'
import { ArrowLeft, ArrowRight } from '@element-plus/icons-vue'
import { useRead, num } from './read'
import ReadState from './ReadState.vue'
import type { Schema } from '@/api/ods'
type Page = Omit<Schema['OdsPage_BatchRow_'], 'items'> & { items: T[] }
const props = defineProps<{
  label: string
  load: (q: { page: number; page_size: number }, s: globalThis.AbortSignal) => Promise<Page>
  empty?: string
  revision?: number
  refreshKey?: number
}>()
const page = ref(1),
  size = ref(20)
const { run, data, error, loading } = useRead<Page>()
async function refresh(n = page.value) {
  page.value = n
  await run((s) => props.load({ page: n, page_size: size.value }, s))
  if (
    data.value &&
    data.value.page === n &&
    n > Math.max(1, Math.ceil(data.value.total / size.value))
  )
    void refresh(Math.max(1, Math.ceil(data.value.total / size.value)))
}
watch(
  () => props.revision,
  () => refresh(1),
  { immediate: true },
)
watch(
  () => props.refreshKey,
  () => refresh(),
)
</script>
<template>
  <ReadState
    :loading="loading"
    :error="error"
    :empty="data && !data.items.length ? empty || '暂无记录' : ''"
    @retry="refresh()"
  >
    <template v-if="data">
      <div class="scroll" tabindex="0" :aria-label="label"><slot :items="data.items" /></div>
      <footer class="pager">
        <span>共 {{ num(data.total) }} 条</span>
        <select :aria-label="label + '每页条数'" v-model.number="size" @change="refresh(1)">
          <option v-for="n in [10, 20, 50, 100]" :key="n" :value="n">{{ n }} 条 / 页</option>
        </select>
        <ElButton
          aria-label="上一页"
          :disabled="page === 1"
          :icon="ArrowLeft"
          @click="refresh(page - 1)"
        />第 {{ page }} 页 / {{ Math.ceil(data.total / size) }}
        <ElButton
          aria-label="下一页"
          :disabled="page * size >= data.total"
          :icon="ArrowRight"
          @click="refresh(page + 1)"
        />
      </footer>
    </template>
  </ReadState>
</template>
