<script setup lang="ts">
import { computed, inject, watch } from 'vue'
import { getFile, type Schema } from '@/api/ods'
import { dateTime, progress, num, taskTypes, useRead } from './read'
import { active, fileTracker, taskHint, useTracker } from './tracking'
import StatusTag from './StatusTag.vue'
import ReadState from './ReadState.vue'
const props = defineProps<{ file: string; id: string }>()
const emit = defineEmits<{ finished: [] }>()
const shared = inject(fileTracker, null)
const successor = useRead<Schema['FileDetail']>()
// 上传回执跟进接续任务。历史详情始终固定在管理员选择的任务上。
const local = useTracker(async (task, wasActive) => {
  if (shared) {
    if (wasActive && shared.id.value !== task.id) emit('finished')
    return
  }
  emit('finished')
  const current = await successor.run((s) => getFile(task.file_id, s))
  if (current?.latest_task_id && current.latest_task_id !== task.id && active(current.status))
    local.follow(current.id, current.latest_task_id)
})
const tracker = computed(() => (shared?.id.value === props.id ? shared : local))
watch(
  () => [props.id, props.file, tracker.value],
  (_, __, onCleanup) => {
    successor.clear()
    if (tracker.value === local) local.follow(props.file, props.id)
    else if (shared) {
      local.stop()
      shared.inDialog.value = true
      onCleanup(() => {
        shared.inDialog.value = false
      })
    }
  },
  { immediate: true },
)
const data = computed(() => tracker.value.data.value)
</script>
<template>
  <ReadState
    :loading="!data && tracker.loading.value"
    :error="tracker.error.value"
    @retry="tracker.load"
  >
    <div v-if="data" class="ods-info">
      <p>{{ taskTypes[data.task_type] }} · {{ data.id }} <StatusTag :status="data.status" /></p>
      <p v-if="data.parent_task_id">前序任务 {{ data.parent_task_id }}</p>
      <p>本次{{ progress(data) }}</p>
      <p>成功 {{ num(data.success_rows) }} 行 · 失败 {{ num(data.failed_rows) }} 行</p>
      <p v-if="data.current_sheet_name">当前工作表 {{ data.current_sheet_name }}</p>
      <p v-if="data.started_at">开始于 {{ dateTime(data.started_at) }}（北京）</p>
      <p v-if="data.finished_at">结束于 {{ dateTime(data.finished_at) }}（北京）</p>
      <p v-if="taskHint(data)">{{ taskHint(data) }}</p>
      <p v-if="shared?.data.value?.parent_task_id === data.id">
        后续任务 {{ shared.data.value.id }} 已创建，可在任务历史中查看进度。
      </p>
      <p v-if="successor.error.value" role="alert">
        暂时无法核对后续任务，请在文件详情查看最新进度。
      </p>
    </div>
  </ReadState>
</template>
