<script setup lang="ts">
import { ref, computed } from 'vue'
import { ElConfigProvider, ElDatePicker, ElSelect, ElOption, ElButton } from 'element-plus'
import 'element-plus/es/components/date-picker/style/css'
import 'element-plus/es/components/select/style/css'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import { Search, RefreshLeft } from '@element-plus/icons-vue'
import AdminSelect from '@/components/common/AdminSelect.vue'
import type { Definition, LogFilters } from '@/api/operationLogs'
import { emptyFilters, toFilters } from './query'

const props = defineProps<{
  definitions: Definition[]
  modules: Map<string, string>
  loading: boolean
  pending: boolean
  error: string
}>()
const emit = defineEmits<{ search: [filters: LogFilters]; reset: []; retry: [] }>()
const draft = ref(emptyFilters())
const invalid = ref('')
const actions = computed(() =>
  props.definitions.filter((d) => !draft.value.module || draft.value.module === d.module),
)
function pickModule() {
  if (!actions.value.some((d) => d.action === draft.value.action)) draft.value.action = ''
}
function pickAction() {
  const action = props.definitions.find((d) => d.action === draft.value.action)
  if (action) draft.value.module = action.module
}
function search() {
  const { start, end } = draft.value
  if (start && end && start > end) {
    invalid.value = '开始日期不能晚于结束日期'
    return
  }
  invalid.value = ''
  emit('search', toFilters(draft.value))
}
function reset() {
  draft.value = emptyFilters()
  invalid.value = ''
  emit('reset')
}
defineExpose({ reset })
function outside(day: Date) {
  return day.getFullYear() < 1000 || day.getFullYear() > 9999
}
</script>
<template>
  <ElConfigProvider :locale="zhCn">
    <form autocomplete="off" @submit.prevent="search">
      <div><span>操作人</span><AdminSelect v-model="draft.operator_id" label="操作人" /></div>
      <div>
        <span>操作模块</span>
        <ElSelect
          v-model="draft.module"
          aria-label="操作模块"
          :disabled="pending || !definitions.length"
          :value-on-clear="''"
          clearable
          placeholder="全部模块"
          @change="pickModule"
        >
          <ElOption v-for="[key, label] in modules" :key="key" :label="label" :value="key" />
        </ElSelect>
      </div>
      <div>
        <span>操作行为</span>
        <ElSelect
          v-model="draft.action"
          aria-label="操作行为"
          :disabled="pending || !definitions.length"
          :value-on-clear="''"
          clearable
          placeholder="全部行为"
          @change="pickAction"
        >
          <ElOption v-for="d in actions" :key="d.action" :label="d.name" :value="d.action" />
        </ElSelect>
      </div>
      <div>
        <span>操作结果</span>
        <ElSelect
          v-model="draft.success"
          aria-label="操作结果"
          :value-on-clear="''"
          clearable
          placeholder="全部结果"
        >
          <ElOption label="成功" value="true" /><ElOption label="失败" value="false" />
        </ElSelect>
      </div>
      <div class="period">
        <span>操作时间（本地）</span>
        <div class="dates">
          <ElDatePicker
            v-model="draft.start"
            aria-label="开始日期"
            placeholder="开始日期"
            type="date"
            value-format="YYYY-MM-DD"
            :value-on-clear="''"
            :disabled-date="outside"
          />
          <span>至</span>
          <ElDatePicker
            v-model="draft.end"
            aria-label="结束日期"
            placeholder="结束日期"
            type="date"
            value-format="YYYY-MM-DD"
            :value-on-clear="''"
            :disabled-date="(day: Date) => outside(day) || day >= new Date(9999, 11, 31)"
          />
        </div>
      </div>
      <div class="buttons">
        <ElButton type="primary" native-type="submit" :icon="Search" :loading="loading"
          >查询</ElButton
        >
        <ElButton :icon="RefreshLeft" @click="reset">重置</ElButton>
      </div>
      <p v-if="invalid" role="alert">{{ invalid }}</p>
      <p v-if="error" role="alert">
        操作定义加载失败，{{ error }} <ElButton @click="emit('retry')">重试</ElButton>
      </p>
    </form>
  </ElConfigProvider>
</template>
<style scoped lang="scss">
form {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px 16px;
  padding: 16px var(--card-padding);
  border-bottom: 1px solid var(--border-default);
}
form > div {
  min-width: 0;
}
form > div > span {
  display: block;
  font-size: 13px;
  font-weight: 500;
  color: var(--text-secondary);
  margin-bottom: 6px;
}
.period,
.buttons {
  grid-column: span 2;
}
.buttons,
.dates {
  display: flex;
  align-items: center;
  gap: 10px;
}
.buttons {
  align-self: end;
  justify-content: flex-end;
}
.dates {
  font-size: 13px;
  color: var(--text-secondary);
}
.dates :deep(.el-date-editor.el-input) {
  width: 100%;
  min-width: 0;
}
p {
  grid-column: 1/-1;
  color: var(--status-danger-text);
}
@container (max-width:780px) {
  form {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .buttons {
    justify-content: start;
  }
}
@container (max-width:390px) {
  form {
    gap: 12px;
  }
  .dates {
    gap: 4px;
  }
  .dates :deep(.el-input__wrapper) {
    padding: 0 6px;
  }
  .dates :deep(.el-input__inner) {
    font-size: 12px;
  }
}
@container (max-width:355px) {
  form {
    grid-template-columns: minmax(0, 1fr);
  }
  .period,
  .buttons {
    grid-column: auto;
  }
  .dates {
    display: grid;
  }
}
</style>
