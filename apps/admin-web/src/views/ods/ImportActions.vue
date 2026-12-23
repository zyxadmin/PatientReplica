<script setup lang="ts">
import { computed, ref, shallowRef, onMounted } from 'vue'
import { ElButton } from 'element-plus'
import AppDialog from '@/components/common/AppDialog.vue'
import { listTasks, type Schema } from '@/api/ods'
import { enabled } from '@/api/ods/availability'
import { blockReasons } from '@/api/ods/validate'
import { startTask, type TaskAction, type VoidResult } from '@/api/ods/write'
import { voidState, isFile } from './voiding'
import VoidAction from './VoidAction.vue'
import { RequestError } from '@/utils/request'
import { useAuthStore } from '@/stores/useAuthStore'
import TaskDetail from './TaskDetail.vue'
import { useWrite } from './write'
import { useRead } from './read'
import { pendingFor } from './reimport'
type FileDetail = Schema['FileDetail']
const props = defineProps<{
  item: FileDetail
  disabled: boolean
  reload: () => Promise<FileDetail | undefined>
}>()
const emit = defineEmits<{
  accepted: [task: Schema['ImportTask']]
  refresh: []
  disposition: [file?: FileDetail]
}>()
function disposition(result?: VoidResult) {
  message.value = ''
  emit('disposition', result && isFile(result) ? result : undefined)
}
const { submit, busy, error, unknown, clear } = useWrite()
const history = useRead<Awaited<ReturnType<typeof listTasks>>>()
const auth = useAuthStore()
const pending = pendingFor(auth.user!)
const voids = voidState(auth.user!)
const fileId = props.item.id
const checking = ref(false)
const open = ref(false)
const accepted = ref('')
const message = ref('')
const action = { RETRY_FAILED_ROWS: 'retry', RESCAN: 'rescan' } satisfies Record<
  Schema['ReimportAction'],
  TaskAction
>
function suggestion(f: FileDetail) {
  if (f.voided_at) return { reason: blockReasons.VOIDED }
  if (f.action_block_reason) return { reason: blockReasons[f.action_block_reason] }
  if (!f.recommended_action || !f.latest_task_id)
    return { reason: '未提供完整处理建议，暂时无法重新导入。' }
  const type = action[f.recommended_action]
  if (!enabled[type]) return { reason: '当前环境暂未开放此类重新导入。' }
  return { type, latest: f.latest_task_id }
}
const current = computed(() => suggestion(props.item))
const confirmation = shallowRef<{ type: TaskAction; latest: string }>()
const unavailable = computed(
  () =>
    props.disabled ||
    busy.value ||
    checking.value ||
    open.value ||
    voids.conflict(props.item) ||
    pending.has(fileId) ||
    !current.value.type,
)
async function begin() {
  if (!auth.canReprocess) return
  if (unavailable.value) return
  checking.value = true
  clear()
  message.value = accepted.value = ''
  const file = await props.reload()
  checking.value = false
  if (!file) return
  const next = suggestion(file)
  if (!next.type) return
  confirmation.value = next
  open.value = true
}
async function reconcile(manual = false) {
  const previous = pending.get(fileId)
  if (!previous || checking.value) return
  checking.value = true
  const page = await history.run((s) => listTasks(fileId, { page: 1, page_size: 20 }, s))
  const file = page && (await props.reload())
  checking.value = false
  if (
    !file ||
    !page ||
    !file.latest_task_id ||
    !page.items.some((t) => t.id === file.latest_task_id)
  ) {
    message.value = '暂时无法核实提交结果，请稍后重新核对。'
    return
  }
  const match = page.items.find(
    (t) =>
      t.parent_task_id === previous.latest &&
      t.task_type === (previous.type === 'retry' ? 1 : 2) &&
      t.id !== previous.latest,
  )
  if (file.latest_task_id !== previous.latest) {
    pending.delete(fileId)
    message.value = match
      ? '历史中查到相关任务 ' + match.id + '，请核对任务进度。'
      : '任务已变更，请核对最新记录。'
  } else if (manual && !match) {
    pending.delete(fileId)
    message.value = '重新核对后暂未查到新任务，请确认历史记录后再操作。'
  } else message.value = '提交结果未知，暂未查到对应任务，请稍后重新核对。'
}
onMounted(() => {
  if (auth.canReprocess && pending.has(fileId)) void reconcile()
})
async function confirm() {
  const plan = confirmation.value
  if (!auth.canReprocess || !open.value || busy.value || !plan || pending.has(fileId)) return
  if (
    props.disabled ||
    voids.conflict(props.item) ||
    current.value.latest !== plan.latest ||
    current.value.type !== plan.type
  ) {
    open.value = false
    message.value = '文件状态已变化，请刷新后重新确认。'
    return
  }
  // 即使导航中断请求，也保留本次会话的只读核对标记。
  pending.set(fileId, { ...plan, batchId: props.item.batch_id })
  let conflict = false
  const task = await submit(
    (s) => startTask(plan.type, fileId, s, plan.latest),
    (e) => {
      if (e instanceof RequestError && e.status === 403) pending.delete(fileId)
      conflict = e instanceof RequestError && e.status === 409
    },
  )
  confirmation.value = undefined
  if (task) {
    pending.delete(fileId)
    accepted.value = task.id
    emit('accepted', task)
  } else {
    open.value = false
    if (unknown.value) {
      message.value = error.value
      await reconcile()
    } else if (error.value) {
      pending.delete(fileId)
      message.value = error.value
      if (conflict) emit('refresh')
    }
  }
}
</script>
<template>
  <div class="spread reimport">
    <div v-if="auth.canReprocess">
      <p v-if="message" role="alert" class="line">
        {{ message }}
        <ElButton v-if="pending.has(fileId)" :loading="checking" @click="reconcile(true)"
          >重新核对</ElButton
        >
      </p>
      <p
        v-if="current.reason && !(disabled && item.action_block_reason === 'ACTIVE_TASK')"
        class="note"
      >
        {{ current.reason }}
      </p>
      <p v-else-if="current.type && !unavailable" class="note">
        文件处理建议 · {{ current.type === 'retry' ? '仅补录失败行' : '重新扫描原始文件' }}
      </p>
    </div>
    <div class="line">
      <ElButton
        v-if="auth.canReprocess"
        type="primary"
        :disabled="unavailable"
        :loading="checking"
        @click="begin"
        >重新导入</ElButton
      >
      <VoidAction
        v-if="auth.canVoid"
        :item="item"
        :disabled="disabled || checking || busy || open"
        @changed="disposition"
      />
    </div>
  </div>
  <AppDialog
    v-if="auth.canReprocess"
    v-model="open"
    :title="accepted ? '任务进度' : '确认重新导入'"
    :locked="busy"
  >
    <div class="ods ods-info">
      <p>{{ item.file_name }} · 文件编号 {{ fileId }}</p>
      <template v-if="accepted">
        <p role="status">任务已受理，请查看执行进度。</p>
        <TaskDetail v-if="open" :file="fileId" :id="accepted" />
      </template>
      <template v-else-if="confirmation">
        <p v-if="confirmation.type === 'retry'">
          本次仅补录尚未成功导入的失败行，保留已成功导入的数据。
        </p>
        <p v-else>本次将重新扫描整个原始文件，补全未导入的数据，保留已成功导入的记录。</p>
        <p>确认后将创建新任务，可在导入任务历史中查看进度。</p>
      </template>
    </div>
    <template #footer>
      <ElButton :disabled="busy" @click="open = false">{{ accepted ? '关闭' : '取消' }}</ElButton>
      <ElButton v-if="confirmation" type="primary" :loading="busy" :disabled="busy" @click="confirm"
        >确认重新导入</ElButton
      >
    </template>
  </AppDialog>
</template>
