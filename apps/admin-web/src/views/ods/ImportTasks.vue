<script setup lang="ts">
import { ref } from 'vue'
import { ElButton } from 'element-plus'
import { listTasks, type Schema } from '@/api/ods'
import AppDialog from '@/components/common/AppDialog.vue'
import { dateTime, taskTypes, progress } from './read'
import PagedList from './PagedList.vue'
import StatusTag from './StatusTag.vue'
import TaskDetail from './TaskDetail.vue'
defineProps<{ id: string }>()
const open = ref(false),
  selected = ref('')
function show(task: Schema['ImportTask']) {
  selected.value = task.id
  open.value = true
}
</script>
<template>
  <section class="panel flush">
    <h2 class="pad">导入任务</h2>
    <!-- @vue-generic {Schema['ImportTask']} -->
    <PagedList label="导入任务列表" :load="(q, s) => listTasks(id, q, s)" v-slot="{ items }">
      <table>
        <thead>
          <tr>
            <th>任务类型 / 编号</th>
            <th>开始时间（北京）</th>
            <th>处理进度</th>
            <th>状态</th>
            <th class="end">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="t in items" :key="t.id">
            <td>
              {{ taskTypes[t.task_type] }}<small>{{ t.id }}</small>
            </td>
            <td>{{ t.started_at ? dateTime(t.started_at) : '尚未开始' }}</td>
            <td>{{ progress(t) }}</td>
            <td><StatusTag :status="t.status" /></td>
            <td class="end">
              <ElButton link type="primary" @click="show(t)">查看进度</ElButton>
            </td>
          </tr>
        </tbody>
      </table>
    </PagedList>
    <AppDialog v-model="open" title="任务进度">
      <TaskDetail v-if="open" :file="id" :id="selected" />
      <template #footer><ElButton @click="open = false">关闭</ElButton></template>
    </AppDialog>
  </section>
</template>
