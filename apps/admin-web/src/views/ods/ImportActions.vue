<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElButton } from 'element-plus'
import AppDialog from '@/components/common/AppDialog.vue'
import type { Schema } from '@/api/ods'
import { actionsEnabled } from '@/api/ods/availability'
import { invalidate, startTask, type TaskAction } from '@/api/ods/write'
import TaskDetail from './TaskDetail.vue'
import { useWrite } from './write'
const props = defineProps<{ item: Schema['BatchDetail'] | Schema['FileDetail'] }>()
const emit = defineEmits<{ refresh: []; history: [] }>()
const file = computed(() => ('file_name' in props.item ? props.item : null))
const name = computed(() =>
  'file_name' in props.item ? props.item.file_name : props.item.batch_name || props.item.batch_no,
)
const disabled = computed(
  () =>
    !actionsEnabled ||
    busy.value ||
    props.item.status < 2 ||
    props.item.status === 6 ||
    !!file.value?.voided_at,
)
const action = ref<TaskAction | 'void'>('void'),
  reason = ref(''),
  open = ref(false),
  accepted = ref('')
const { submit, busy, error, unknown, clear } = useWrite()
const label = computed(() =>
  action.value === 'retry'
    ? '重试失败行'
    : action.value === 'rescan'
      ? '整文件重扫'
      : file.value
        ? '作废文件'
        : '整批作废',
)
const tracked = ref(false)
function begin(type: typeof action.value) {
  if (disabled.value) return
  action.value = type
  accepted.value = ''
  reason.value = ''
  tracked.value = false
  clear()
  open.value = true
}
watch(open, (v) => {
  if (!v && (tracked.value || unknown.value)) emit('refresh')
})
async function confirm() {
  if (disabled.value || !open.value || accepted.value || unknown.value) return
  const id = props.item.id
  if (action.value === 'void') {
    if (!reason.value.trim()) return
    const result = await submit((s) =>
      invalidate(file.value ? 'file' : 'batch', id, reason.value, s),
    )
    if (result) {
      tracked.value = true
      open.value = false
    }
    return
  }
  const type = action.value
  const task = await submit((s) => startTask(type, id, s))
  if (task) {
    accepted.value = task.id
    tracked.value = true
  }
  if (task || unknown.value) emit('history')
}
</script>
<template>
  <div class="line">
    <small v-if="!actionsEnabled">{{ file ? '重试、重扫和作废' : '整批作废' }}暂未开放</small>
    <template v-if="file">
      <ElButton :disabled="disabled || !file.failed_rows" @click="begin('retry')"
        >重试失败行</ElButton
      >
      <ElButton :disabled="disabled" @click="begin('rescan')">整文件重扫</ElButton>
    </template>
    <ElButton :disabled="disabled" type="danger" plain @click="begin('void')">{{
      file ? '作废文件' : '整批作废'
    }}</ElButton>
  </div>
  <AppDialog v-model="open" :title="accepted ? '任务进度' : label" :locked="busy">
    <div class="ods ods-info">
      <p>{{ name }} · 编号 {{ item.id }}</p>
      <template v-if="accepted">
        <p>已受理，请查看任务进度。</p>
        <TaskDetail v-if="open" :file="item.id" :id="accepted" />
      </template>
      <template v-else-if="action === 'void'">
        <p>
          {{
            file ? '该文件' : '批次下所有有效文件'
          }}将从有效统计中移除。保留历史记录，本操作无法撤销。
        </p>
        <label class="field"
          >作废原因<input
            v-model="reason"
            required
            maxlength="255"
            :disabled="busy || unknown"
            placeholder="请说明原因，最多 255 字"
        /></label>
      </template>
      <p v-else-if="action === 'retry'">仅重试未解决的失败行，不覆盖已成功记录。将创建新任务。</p>
      <p v-else>重新扫描完整文件，核验已存行并保留原值。将创建新任务。</p>
      <p v-if="error" role="alert">{{ error }}</p>
    </div>
    <template #footer>
      <ElButton :disabled="busy" @click="open = false">{{
        accepted || unknown ? '关闭' : '取消'
      }}</ElButton>
      <ElButton
        v-if="!accepted && !unknown"
        :type="action === 'void' ? 'danger' : 'primary'"
        :loading="busy"
        :disabled="busy || (action === 'void' && !reason.trim())"
        @click="confirm"
        >确认{{ label }}</ElButton
      >
    </template>
  </AppDialog>
</template>
