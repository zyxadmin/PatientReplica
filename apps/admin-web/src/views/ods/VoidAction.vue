<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { ElButton, ElInput } from 'element-plus'
import 'element-plus/es/components/input/style/css'
import AppDialog from '@/components/common/AppDialog.vue'
import { useAuthStore } from '@/stores/useAuthStore'
import { enabled } from '@/api/ods/availability'
import { invalidate, reasonLength, type VoidResult } from '@/api/ods/write'
import { RequestError } from '@/utils/request'
import { useRead } from './read'
import { useWrite } from './write'
import { hasTask, inspect, isFile, sameScope, voided, voidState, type Snapshot } from './voiding'

const props = defineProps<{ item: VoidResult; disabled: boolean }>()
const emit = defineEmits<{ changed: [result?: VoidResult] }>()
const auth = useAuthStore()
const state = voidState(auth.user!)
const scope = isFile(props.item) ? 'file' : 'batch'
const label = scope === 'file' ? '作废文件' : '整批作废'
const check = useRead<Snapshot>()
const write = useWrite()
const busy = computed(() => check.loading.value || write.busy.value)
const open = ref(false)
const confirming = ref(false)
const draft = ref('')
const length = computed(() => reasonLength(draft.value))
const invalid = computed(() => !length.value || length.value > 255)
const plan = shallowRef<Snapshot>()
const message = ref('')
const pending = computed(() => state.pending(props.item))
const completed = computed(() => voided(props.item))
// 刷新或轮询可能先于核对请求确认作废。已确认的终态优先于提交时的提示。
watch(completed, (done) => {
  if (!done) return
  message.value = ''
  check.clear()
})
const related = computed(() => !voided(props.item) && !pending.value && state.conflict(props.item))
const unavailable = computed(() => {
  const item = props.item
  if (voided(item)) return '已作废，历史记录仍可查看。'
  if (!enabled[scope]) return '当前环境暂未开放此操作。'
  if (hasTask(item)) return '有任务等待处理或正在导入，请在结束后操作。'
  if (state.conflict(item))
    return scope === 'batch'
      ? '请先在相关文件详情中核对待确认的操作。'
      : '请先核对文件或所属批次的待确认操作。'
  if (props.disabled) return '请等待数据刷新或检查加载结果。'
  return ''
})
let disposed = false
function reset() {
  draft.value = ''
  confirming.value = false
  plan.value = undefined
}
watch(
  open,
  (visible) => {
    if (!visible) reset()
  },
  { flush: 'sync' },
)
onBeforeUnmount(() => {
  disposed = true
  reset()
})

async function review() {
  const result = await check.run((s) => inspect(props.item, s))
  check.clear()
  if (disposed || !auth.user) return
  if (!result || result.blocked || voided(result.detail) || unavailable.value) {
    open.value = false
    message.value = result?.blocked
      ? '有文件正在等待或正在导入，暂时不能作废。'
      : result
        ? '状态已变化，请刷新后重新确认。'
        : '无法核对作废范围，请刷新后重试。'
    emit('changed')
    return
  }
  return result
}
async function begin() {
  if (busy.value || open.value || unavailable.value) return
  message.value = ''
  const result = await review()
  if (!result) return
  plan.value = result
  open.value = true
}
async function reconcile(manual = false, refusal = '') {
  if (busy.value || !pending.value) return
  const found = await check.run((s) => inspect(props.item, s, true))
  check.clear()
  if (disposed || !auth.user || !pending.value || completed.value) return
  if (found && voided(found.detail)) {
    state.done(found.detail)
  } else if (found && (manual || refusal)) {
    state.release(props.item)
    message.value = refusal || '重新核对后未查到作废结果，如仍需作废，请重新确认。'
  } else {
    message.value = refusal || '作废结果尚未核实，请稍后重新核对。'
  }
  emit('changed', found?.detail)
}
async function send() {
  const original = plan.value
  if (!open.value || !confirming.value || !original || busy.value || invalid.value) return
  const latest = await review()
  if (!auth.canVoid || !latest || disposed) return
  if (!sameScope(original, latest) || !open.value || unavailable.value) {
    open.value = false
    message.value = '作废范围或文件状态已变化，请重新确认。'
    emit('changed')
    return
  }
  const target = latest.detail
  state.start(target)
  let status: number | undefined
  let refusal = ''
  const result = await write.submit(
    async (session) => {
      const receipt = await invalidate(scope, target.id, draft.value, session, !auth.canReadRecords)
      if (
        receipt.institution_id !== target.institution_id ||
        (isFile(target) &&
          (!isFile(receipt) ||
            receipt.batch_id !== target.batch_id ||
            receipt.status !== target.status ||
            receipt.file_hash !== target.file_hash)) ||
        (!isFile(target) && (isFile(receipt) || receipt.batch_no !== target.batch_no))
      )
        throw new RequestError('作废回执与文件不符', 'INVALID_RESPONSE')
      return receipt
    },
    (err) => {
      if (!(err instanceof RequestError)) return
      status = err.status
      if (status === 403) state.release(target)
      if (status === 409 && err.code === 'ODS_ACTIVE_TASK')
        refusal = '有文件正在等待或正在导入，请在任务结束后再操作。'
      if (status === 409 && err.code === 'ODS_ALREADY_VOIDED')
        refusal = '目标已被作废，请核对最新状态。'
    },
  )
  if (disposed || !auth.user) return
  open.value = false
  if (result) {
    state.done(result)
    emit('changed', result)
  } else if (write.unknown.value || status === 409 || status === 503) {
    await reconcile(false, write.unknown.value ? '' : refusal || write.error.value)
  } else {
    state.release(target)
    message.value = write.error.value
    if (status === 404) emit('changed')
  }
}
</script>
<template>
  <ElButton
    class="void-action"
    type="danger"
    plain
    :disabled="!!unavailable || busy || open"
    :title="unavailable"
    @click="begin"
    >{{ label }}</ElButton
  >
  <span v-if="completed" role="status" class="note void-notice">
    {{ scope === 'file' ? '文件已作废，可重新上传相同内容。' : '本批有效文件已全部作废。' }}
  </span>
  <span v-else-if="message || pending" role="alert" class="note void-notice">
    {{ message || (busy ? '正在核对作废结果…' : '作废结果待核对。') }}
    <ElButton v-if="pending && !write.busy.value" :disabled="busy" @click="reconcile(true)"
      >重新核对</ElButton
    >
  </span>
  <span v-else-if="related && !disabled" class="note void-notice">{{ unavailable }}</span>
  <AppDialog
    v-model="open"
    :title="confirming ? '确认' + label : label"
    :width="510"
    :locked="busy"
  >
    <div v-if="plan" class="ods ods-info">
      <div v-if="isFile(plan.detail)">
        <strong>{{ plan.detail.file_name }}</strong>
        <p class="note">仅作废当前文件 · 文件编号 {{ plan.detail.id }}</p>
      </div>
      <div v-else>
        <strong>{{ plan.detail.batch_name || '未命名批次' }}</strong>
        <p class="note">{{ plan.detail.institution_name }} · {{ plan.detail.batch_no }}</p>
        <p>本次作废 {{ plan.targets.length }} 份有效文件，已作废文件的记录保持不变。</p>
        <ul class="void-files">
          <li v-for="row in plan.targets" :key="row.id">{{ row.file_name }} · {{ row.id }}</li>
        </ul>
      </div>
      <p>作废后不再计入有效统计，保留原件和历史记录。不能重新导入，可重新上传相同内容。</p>
      <strong class="danger">作废不可撤销。{{ confirming ? '请核对作废范围和原因。' : '' }}</strong>
      <template v-if="!confirming">
        <label for="ods-void-reason">作废原因（必填）</label>
        <ElInput
          id="ods-void-reason"
          v-model="draft"
          type="textarea"
          :aria-invalid="length > 255 || (!!draft && !length)"
          :rows="3"
          placeholder="请简述原因，避免填写患者信息"
        />
        <p class="note" :class="{ danger: length > 255 || (draft && !length) }">
          去除首尾空白后须为 1 至 255 个字符 · 已填 {{ length }} 个
        </p>
      </template>
      <p v-else class="void-reason">作废原因 · {{ draft.trim() }}</p>
    </div>
    <template #footer>
      <ElButton :disabled="busy" @click="open = false">取消</ElButton>
      <ElButton v-if="!confirming" type="primary" :disabled="invalid" @click="confirming = true"
        >下一步</ElButton
      >
      <template v-else>
        <ElButton :disabled="busy" @click="confirming = false">返回修改</ElButton>
        <ElButton
          class="ods-confirm-void"
          type="danger"
          :disabled="busy || invalid"
          :loading="busy"
          @click="send"
          >确认{{ label }}</ElButton
        >
      </template>
    </template>
  </AppDialog>
</template>
