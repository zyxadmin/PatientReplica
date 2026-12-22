<script setup lang="ts">
import { ref } from 'vue'
import { ElButton } from 'element-plus'
import { listTasks, type Schema } from '@/api/ods'
import AppDialog from '@/components/common/AppDialog.vue'
import { dateTime, taskTypes, progress, num } from './read'
import { active, taskHint } from './tracking'
import PagedList from './PagedList.vue'
import StatusTag from './StatusTag.vue'
import TaskDetail from './TaskDetail.vue'
const props = defineProps<{ id: string; live?: Schema['ImportTask']; refreshKey: number }>()
const emit = defineEmits<{ observed: [items: Schema['ImportTask'][]]; finished: [] }>()
async function load(q: Parameters<typeof listTasks>[1], signal: globalThis.AbortSignal) {
  const result = await listTasks(props.id, q, signal)
  signal.throwIfAborted()
  emit('observed', result.items)
  return result
}
function latest(row: Schema['ImportTask']) {
  return active(row.status) && props.live?.id === row.id ? props.live : row
}
const open = ref(false),
  selected = ref('')
function show(task: Schema['ImportTask']) {
  selected.value = task.id
  open.value = true
}
</script>
<template>
  <section class="panel flush">
    <h2 class="pad">导入任务历史</h2>
    <!-- @vue-generic {Schema['ImportTask']} -->
    <PagedList label="导入任务列表" :refresh-key="refreshKey" :load="load" v-slot="{ items }">
      <table>
        <thead>
          <tr>
            <th>任务类型 / 编号</th>
            <th>开始 / 结束（北京）</th>
            <th>本次处理结果</th>
            <th>状态</th>
            <th class="end">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="t in items.map(latest)" :key="t.id">
            <td>
              {{ taskTypes[t.task_type] }}<small>{{ t.id }}</small>
              <small v-if="t.parent_task_id">前序 {{ t.parent_task_id }}</small>
            </td>
            <td>
              {{ t.started_at ? dateTime(t.started_at) : '未开始'
              }}<small>{{ t.finished_at ? dateTime(t.finished_at) : '—' }}</small>
            </td>
            <td>
              {{ progress(t)
              }}<small>成功 {{ num(t.success_rows) }} 行 · 失败 {{ num(t.failed_rows) }} 行</small>
            </td>
            <td>
              <StatusTag :status="t.status" /><small v-if="t.dispatch_error_code" class="wrap">{{
                taskHint(t)
              }}</small>
            </td>
            <td class="end">
              <ElButton link type="primary" @click="show(t)">查看进度</ElButton>
            </td>
          </tr>
        </tbody>
      </table>
    </PagedList>
    <AppDialog v-model="open" title="任务进度">
      <TaskDetail v-if="open" :file="id" :id="selected" @finished="emit('finished')" />
      <template #footer><ElButton @click="open = false">关闭</ElButton></template>
    </AppDialog>
  </section>
</template>
