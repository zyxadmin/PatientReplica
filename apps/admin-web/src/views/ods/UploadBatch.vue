<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { ElButton } from 'element-plus'
import { Upload as UploadIcon } from '@element-plus/icons-vue'
import AppDialog from '@/components/common/AppDialog.vue'
import type { Schema } from '@/api/ods'
import { acceptsUpload, upload, Refusal, type Results, type Upload } from '@/api/ods/write'
import { num } from './read'
import { useWrite } from './write'
import InstitutionPicker from './InstitutionPicker.vue'
import TaskDetail from './TaskDetail.vue'
import { useAuthStore } from '@/stores/useAuthStore'
const auth = useAuthStore()
const emit = defineEmits<{ changed: []; detail: [id: string] }>()
const { busy, error, submit, clear, unknown } = useWrite()
const open = ref(false),
  institution = ref<string | null>(null),
  name = ref(''),
  from = ref(''),
  to = ref(''),
  remark = ref('')
const files = shallowRef<Upload['files']>([])
const receipt = shallowRef<Schema['UploadReceipt']>()
const results = shallowRef<Results>([])
const task = ref<Schema['AcceptedFile']>()
const discard = ref(false)
const dirty = computed(
  () =>
    !receipt.value &&
    !!(
      files.value.length ||
      institution.value ||
      name.value ||
      from.value ||
      to.value ||
      remark.value
    ),
)
let key = ''
function reset() {
  institution.value = null
  name.value = from.value = to.value = remark.value = key = ''
  files.value = []
  receipt.value = task.value = undefined
  discard.value = false
  clear()
}
watch(
  [institution, name, from, to, remark, files],
  () => {
    key = ''
    results.value = []
    clear()
  },
  { flush: 'sync' },
)
function select(event: globalThis.Event) {
  const input = event.target as globalThis.HTMLInputElement
  files.value = [...files.value, ...Array.from(input.files ?? [])]
  input.value = ''
}
function reason(code: string) {
  switch (code) {
    case 'EMPTY_FILE':
      return '空文件'
    case 'INVALID_EXTENSION':
    case 'UNSUPPORTED_FILE_TYPE':
      return '仅支持 .xlsx 文件'
    case 'INVALID_FILE_SIGNATURE':
      return '文件内容与 .xlsx 格式不符'
    case 'FILE_TOO_LARGE':
      return '文件过大'
    default:
      return '请核实文件内容和格式'
  }
}
async function send() {
  if (!auth.canUpload || busy.value || receipt.value) return
  if (!institution.value) {
    error.value = '请选择已启用的医疗机构'
    return
  }
  if (from.value && to.value && from.value > to.value) {
    error.value = '数据起日不得晚于止日'
    return
  }
  if (!files.value.length) {
    error.value = '请选择 Excel 文件'
    return
  }
  if (!files.value.every(acceptsUpload)) {
    error.value = '仅支持 .xlsx 文件，请移除其他格式的文件'
    return
  }
  const input: Upload = {
    institution_id: institution.value,
    files: files.value,
    ...(auth.canReadRecords ? { batch_name: name.value.trim() } : {}),
    data_start_date: from.value,
    data_end_date: to.value,
    remark: remark.value.trim(),
  }
  key ||= Array.from(globalThis.crypto.getRandomValues(new Uint8Array(16)), (v) =>
    v.toString(16).padStart(2, '0'),
  ).join('')
  results.value = []
  // 重放本身未受理，不能据此排除上一次请求已提交。
  const unresolved = unknown.value
  const value = await submit(
    (s) => upload(input, key, s),
    (e) => {
      if (e instanceof Refusal) {
        results.value = e.files
        error.value = '无文件受理，请核对下方结果 · 请求号 ' + e.requestId
      }
    },
  )
  if (!value) {
    if (unresolved) unknown.value = true
    if (!unknown.value) key = ''
    return
  }
  receipt.value = value
  results.value = value.files
  emit('changed')
}
function exit() {
  if (dirty.value && !discard.value) discard.value = true
  else open.value = false
}
</script>
<template>
  <ElButton type="primary" :icon="UploadIcon" @click="open = true">新建导入批次</ElButton>
  <AppDialog
    v-model="open"
    :title="task ? '任务进度' : receipt ? '导入受理结果' : '新建导入批次'"
    :width="task ? 460 : 730"
    :locked="busy || dirty"
    @closed="reset"
  >
    <div v-if="open" class="ods upload-form">
      <TaskDetail v-if="task" :file="task.file_id" :id="task.task_id" @finished="emit('changed')" />
      <p v-else-if="discard">
        关闭将清除已选文件、表单和本次重放信息。{{
          unknown ? '提交结果尚未确认，请先核实批次记录。' : ''
        }}
      </p>
      <template v-else>
        <div v-if="!receipt" class="fields">
          <div class="field">
            医疗机构（必选）<InstitutionPicker
              v-model="institution"
              enabled-only
              :disabled="busy"
            />
          </div>
          <label v-if="auth.canReadRecords" class="field"
            >批次名称<input v-model="name" :disabled="busy" maxlength="128" placeholder="选填"
          /></label>
          <label class="field">数据起日<input v-model="from" :disabled="busy" type="date" /></label>
          <label class="field">数据止日<input v-model="to" :disabled="busy" type="date" /></label>
          <label class="field full"
            >备注<input
              v-model="remark"
              :disabled="busy"
              maxlength="255"
              placeholder="选填，最多 255 字"
          /></label>
          <div class="full upload-box">
            <div class="line">
              <label class="choose"
                >{{ files.length ? '继续添加文件' : '选择 Excel 文件'
                }}<input type="file" accept=".xlsx" multiple :disabled="busy" @change="select"
              /></label>
              <span>{{ files.length ? '已选 ' + files.length + ' 份' : '支持多选' }}</span>
            </div>
            <small>仅限 .xlsx。同一机构按文件内容查重。</small>
          </div>
        </div>
        <div v-else class="mock">
          <strong>{{ receipt.batch_no }}</strong>
          <p>
            受理 {{ receipt.accepted_count }} 份 · 重复 {{ receipt.duplicate_count }} 份 · 拒绝
            {{ receipt.rejected_count }} 份。受理后请查看任务进度。
          </p>
        </div>
        <p v-if="error" role="alert">{{ error }}</p>
        <p v-if="unknown" class="note">
          原请求结果仍待核实。原样提交可沿用同一请求，修改内容将生成新请求。
        </p>
        <div v-if="files.length" class="scroll queue">
          <table>
            <thead>
              <tr>
                <th>文件（{{ files.length }}）</th>
                <th>受理结果</th>
                <th class="end">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(file, i) in files" :key="i">
                <td class="wrap">
                  {{ i + 1 }}. {{ file.name }}<small>{{ num(file.size) }} 字节</small>
                </td>
                <td class="wrap">
                  <template v-if="results[i]?.result === 'ACCEPTED'"
                    >已受理<small>任务 {{ results[i].task_id }}</small></template
                  >
                  <template v-else-if="results[i]?.result === 'DUPLICATE'"
                    >重复<small
                      >批次 {{ results[i].existing_batch_id }} · 文件
                      {{ results[i].existing_file_id }}</small
                    ></template
                  >
                  <template v-else-if="results[i]?.result === 'REJECTED'"
                    >拒绝<small>{{ reason(results[i].reason_code) }}</small></template
                  >
                  <template v-else>{{ busy ? '提交中' : unknown ? '待核实' : '待提交' }}</template>
                </td>
                <td class="end">
                  <ElButton
                    v-if="results[i]?.result === 'ACCEPTED'"
                    link
                    type="primary"
                    @click="task = results[i]"
                    >查看进度</ElButton
                  >
                  <ElButton
                    v-else-if="!receipt"
                    link
                    :disabled="busy"
                    @click="files = files.filter((_, index) => index !== i)"
                    >移除</ElButton
                  >
                  <span v-else>—</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
    </div>
    <template #footer>
      <ElButton v-if="task" @click="task = undefined">返回受理结果</ElButton>
      <template v-else-if="discard"
        ><ElButton @click="discard = false">继续编辑</ElButton
        ><ElButton type="danger" @click="exit">放弃草稿</ElButton></template
      >
      <template v-else>
        <ElButton :disabled="busy" @click="exit">{{ receipt ? '关闭' : '取消' }}</ElButton>
        <ElButton v-if="receipt" type="primary" @click="emit('detail', receipt.batch_id)"
          >查看批次</ElButton
        >
        <ElButton v-else type="primary" :disabled="busy" @click="send">提交导入</ElButton>
      </template>
    </template>
  </AppDialog>
</template>
<style scoped lang="scss">
.upload-form {
  gap: 12px;
}
.fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px 16px;
}
.full {
  grid-column: 1/-1;
}
.upload-box {
  background: var(--bg-subtle);
  border: 1px dashed var(--border-default);
  border-radius: var(--radius-control);
  padding: 12px;
}
.upload-box small {
  margin-top: 6px;
}
.choose {
  position: relative;
  border-radius: var(--radius-control);
  background: var(--bg-surface);
  color: var(--color-action);
  border: 1px solid var(--border-default);
  padding: 7px 12px;
  font-weight: 500;
  &:focus-within {
    outline: 2px solid var(--color-primary);
  }
  input[type='file'] {
    cursor: pointer;
    position: absolute;
    inset: 0;
    height: 100%;
    opacity: 0;
  }
}
.queue table {
  table-layout: fixed;
}
.queue .wrap {
  min-width: 0;
}
.queue .end {
  width: 108px;
}
@container (max-width:480px) {
  .queue :is(td, th) {
    padding: 6px;
  }
  .queue .end {
    width: 74px;
  }
}
.queue {
  max-height: 28vh;
}
.queue th {
  position: sticky;
  top: 0;
  z-index: 2;
}
@media (max-width: 560px) {
  .fields {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
