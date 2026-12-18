<script setup lang="ts">
import { ref, computed } from 'vue'
import { ElSelect, ElOption } from 'element-plus'
import 'element-plus/es/components/select/style/css'
import { listCreators, type AdminOption } from '@/api/adminUsers'
import { useAdminRead } from '@/composables/useAdminRead'
defineProps<{ label: string }>()
const value = defineModel<string>({ required: true })
const items = ref<AdminOption[]>([])
const keyword = ref('')
const page = ref(0)
const more = ref(false)
const { run, cancel, loading, error } = useAdminRead()
const open = ref(false)
const tooLong = computed(() => Array.from(keyword.value).length > 50)
function load(n: number) {
  if (!open.value || tooLong.value) return
  void run(
    (signal) => listCreators({ keyword: keyword.value, page: n, page_size: 10 }, signal),
    (data) => {
      const all = new Map(items.value.map((item) => [item.id, item]))
      for (const item of data.items) all.set(item.id, item)
      items.value = Array.from(all.values())
      page.value = n
      more.value = n * data.page_size < data.total
    },
  )
}
function search(text: string) {
  cancel()
  keyword.value = text.trim()
  items.value = []
  page.value = 0
  more.value = false
  load(1)
}
function visibility(visible: boolean) {
  open.value = visible
  // 键盘直接输入时，remote-method 可能先于 visible-change 触发。
  if (visible) load(1)
  else search('')
}
function nextPage() {
  if (open.value && !loading.value && (more.value || error.value)) load(page.value + 1)
}
function keydown(event: globalThis.KeyboardEvent) {
  if (event.key === 'PageDown' && open.value) {
    event.preventDefault()
    nextPage()
  }
}
</script>
<template>
  <div @keydown.capture="keydown">
    <ElSelect
      v-model="value"
      :aria-label="label"
      filterable
      remote
      clearable
      remote-show-suffix
      :value-on-clear="''"
      :remote-method="search"
      :debounce="250"
      placeholder="搜索用户名或姓名"
      @visible-change="visibility"
    >
      <ElOption
        v-for="person in items"
        :key="person.id"
        :label="person.real_name + '（' + person.username + '）'"
        :value="person.id"
      />
      <template #empty
        ><p class="hint" role="status">
          {{ tooLong ? '请输入不超过 50 个字符' : loading ? '搜索中…' : error || '未找到' + label }}
        </p></template
      >
      <template v-if="error || more" #footer>
        <p v-if="error && items.length" role="alert">{{ error }}</p>
        <button
          type="button"
          class="more"
          :disabled="loading"
          @mousedown.prevent
          title="可按 Page Down 加载"
          @click="nextPage"
        >
          {{ loading ? '加载中…' : error ? '重试' : '加载更多' }}
        </button>
      </template>
    </ElSelect>
  </div>
</template>
<style scoped lang="scss">
.hint,
.more {
  text-align: center;
  padding: 10px;
  color: var(--text-secondary);
  font-size: 14px;
}
.more {
  width: 100%;
  cursor: pointer;
  color: var(--color-action);
  background: transparent;
  border: none;
  padding: 4px;
}
.more:hover {
  text-decoration: underline;
}
</style>
