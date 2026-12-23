<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElButton, ElOption } from 'element-plus'
import FilterSelect from './FilterSelect.vue'
import AppDialog from '@/components/common/AppDialog.vue'
import { getIssue, listIssues, odsId, type IssueQuery, type Schema } from '@/api/ods'
import { dateTime, useRead } from './read'
import PagedList from './PagedList.vue'
import ReadState from './ReadState.vue'
import { useAuthStore } from '@/stores/useAuthStore'
const auth = useAuthStore()
const props = defineProps<{ file?: string; refreshKey?: number }>()
const levels = ['', '文件', '工作表', '行']
const draft = ref<IssueQuery>({}),
  filters = ref<IssueQuery>({}),
  revision = ref(0),
  more = ref(false),
  invalid = ref('')
const router = useRouter(),
  open = ref(false),
  current = ref('')
const { data, run, clear, loading, error } = useRead<Schema['IssueDetail']>()
const ids = ['batch_id', 'file_id', 'sheet_id', 'task_id'] as const
const labels = {
  batch_id: '批次 ID',
  file_id: '文件 ID',
  sheet_id: '工作表 ID',
  task_id: '任务 ID',
}
function search(reset = false) {
  if (reset) {
    draft.value = {}
    more.value = false
  }
  invalid.value = ''
  for (const key of ids)
    if (draft.value[key] && !odsId(draft.value[key])) {
      invalid.value = labels[key] + ' 格式无效'
      more.value = true
      return
    }
  filters.value = { ...draft.value }
  revision.value++
}
function load(q: IssueQuery, s: globalThis.AbortSignal) {
  return listIssues({ ...filters.value, ...q, file_id: props.file || filters.value.file_id }, s)
}
function detail(id: string) {
  open.value = true
  current.value = id
  void run(async (s) => {
    const issue = await getIssue(id, s)
    if (props.file && issue.file_id !== props.file) throw new Error()
    return issue
  })
}
watch(
  () => props.refreshKey,
  () => {
    if (open.value) detail(current.value)
  },
)
function description(item: Schema['ImportIssue']) {
  return item.error_code === 'EXECUTION_EXHAUSTED'
    ? '导入中断，自动恢复次数已达上限，请查看文件处理建议。'
    : item.error_message
}
function locate(item: Schema['ImportIssue']) {
  open.value = false
  void router.push({
    query: {
      tab: props.file ? undefined : 'issues',
      batch: item.batch_id,
      file: item.file_id,
      ...(auth.canReadRecords
        ? {
            sheet: item.sheet_id || undefined,
            view: item.sheet_id ? 'raw' : 'info',
            row: item.row_no || undefined,
            col: item.column_no || undefined,
          }
        : {}),
    },
  })
}
</script>
<template>
  <form class="filters" aria-label="异常筛选" @submit.prevent="search()" autocomplete="off">
    <FilterSelect v-model="draft.severity" label="严重程度" all="全部">
      <ElOption :value="1" label="阻断错误" />
      <ElOption :value="2" label="质量提示" />
    </FilterSelect>
    <FilterSelect v-model="draft.error_level" label="异常层级" all="全部层级">
      <ElOption v-for="i in 3" :key="i" :value="i" :label="levels[i]" />
    </FilterSelect>
    <FilterSelect v-model="draft.status" label="处理状态" all="全部状态">
      <ElOption :value="0" label="未解决" />
      <ElOption :value="1" label="已解决" />
    </FilterSelect>
    <label
      >错误码<input v-model.trim="draft.error_code" maxlength="64" placeholder="输入错误码"
    /></label>
    <template v-if="more"
      ><label v-for="key in ids.filter((k) => !file || k !== 'file_id')" :key="key"
        >{{ labels[key]
        }}<input maxlength="20" inputmode="numeric" v-model.trim="draft[key]" /></label
    ></template>
    <div class="actions">
      <span v-if="invalid" role="alert">{{ invalid }}</span><ElButton
        link
        type="primary"
        @click="more = !more"
        >{{ more ? '收起筛选' : '高级筛选' }}</ElButton
      >
      <ElButton @click="search(true)">重置</ElButton
      ><ElButton type="primary" native-type="submit">查询</ElButton>
    </div>
  </form>
  <PagedList
    label="导入异常列表"
    :load="load"
    :revision="revision"
    :refresh-key="refreshKey"
    :empty="
      Object.values(filters).some((v) => v != null && v !== '')
        ? '没有匹配的异常，可重置筛选'
        : '暂无异常'
    "
    v-slot="{ items }"
  >
    <table>
      <thead>
        <tr>
          <th>严重程度</th>
          <th>异常说明</th>
          <th>工作表 / 位置</th>
          <th>处理状态</th>
          <th class="end">操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="i in items" :key="i.id">
          <td>
            <span class="ods-tag" :data-tone="i.severity === 1 ? 'danger' : 'warning'">{{
              i.severity === 1 ? '阻断错误' : '质量提示'
            }}</span>
          </td>
          <td class="wrap">
            {{ description(i) }}<small>{{ i.error_code }}</small>
          </td>
          <td class="wrap">
            {{ i.sheet_name || '文件 ' + i.file_id
            }}<small
              >{{ levels[i.error_level] }}级 {{ i.row_no ? '第 ' + i.row_no + ' 行' : '' }}
              {{ i.column_no ? '第 ' + i.column_no + ' 列' : '' }}</small
            >
          </td>
          <td>{{ i.status ? '已解决' : '未解决' }}</td>
          <td class="end">
            <ElButton type="primary" link @click="detail(i.id)">详情</ElButton
            ><ElButton
              v-if="auth.canReadRecords && i.sheet_id && i.row_no"
              type="primary"
              link
              @click="locate(i)"
              >定位原行</ElButton
            >
          </td>
        </tr>
      </tbody>
    </table>
  </PagedList>
  <AppDialog v-model="open" title="异常详情" @closed="clear">
    <ReadState :loading="loading" :error="error" @retry="detail(current)"
      ><div v-if="data" class="ods-info">
        <p>{{ description(data) }}</p>
        <p>
          {{ data.error_code }} · {{ data.error_stage }} · {{ levels[data.error_level] }}级 ·
          {{ data.severity === 1 ? '阻断错误' : '质量提示' }}
        </p>
        <p>批次 {{ data.batch_id }} · 文件 {{ data.file_id }} · 任务 {{ data.task_id }}</p>
        <p>
          {{ data.sheet_name || '文件' }} {{ data.cell_address || '' }}
          {{ data.row_no ? '第 ' + data.row_no + ' 行' : '' }}
          {{ data.column_no ? '第 ' + data.column_no + ' 列' : '' }}
        </p>
        <p>
          {{ dateTime(data.created_at) }}（北京） ·
          {{ data.status ? '已解决' : data.retryable ? '未解决，可重试' : '未解决' }}
        </p>
        <p v-if="data.resolved_at">
          解决于 {{ dateTime(data.resolved_at) }}（北京） · 任务 {{ data.resolved_task_id || '—' }}
        </p>
      </div></ReadState
    >
    <template #footer
      ><ElButton @click="open = false">关闭</ElButton
      ><ElButton v-if="data" type="primary" @click="locate(data)">{{
        auth.canReadRecords && data.sheet_id ? '查看工作表' : '查看文件'
      }}</ElButton></template
    >
  </AppDialog>
</template>
