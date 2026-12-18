<script setup lang="ts">
import { watch, onBeforeUnmount } from 'vue'
import { getTask, type Schema } from '@/api/ods'
import { dateTime, progress, num, taskTypes, useRead } from './read'
import StatusTag from './StatusTag.vue'
import ReadState from './ReadState.vue'
const props = defineProps<{ file: string; id: string }>()
const { run, data, error, loading, clear } = useRead<Schema['ImportTask']>()
let timer: number | undefined
function stop() {
  globalThis.window.clearTimeout(timer)
  clear()
}
async function load() {
  stop()
  const id = props.id,
    file = props.file
  await run(async (signal) => {
    const task = await getTask(id, signal)
    if (task.file_id !== file) throw new Error()
    return task
  })
  if (data.value?.id === id && data.value.status <= 1)
    timer = globalThis.window.setTimeout(load, 5000)
}
watch(() => [props.id, props.file], load, { immediate: true })
onBeforeUnmount(stop)
</script>
<template>
  <ReadState :loading="loading" :error="error" @retry="load">
    <div v-if="data" class="ods-info">
      <p>{{ taskTypes[data.task_type] }} · {{ data.id }} <StatusTag :status="data.status" /></p>
      <p>{{ progress(data) }}</p>
      <p>成功 {{ num(data.success_rows) }} 行 · 失败 {{ num(data.failed_rows) }} 行</p>
      <p v-if="data.current_sheet_name">当前工作表 {{ data.current_sheet_name }}</p>
      <p v-if="data.parent_task_id">原任务 {{ data.parent_task_id }}</p>
      <p v-if="data.finished_at">结束于 {{ dateTime(data.finished_at) }}（北京）</p>
      <p v-if="data.status <= 1">每 5 秒刷新一次</p>
    </div>
  </ReadState>
</template>
