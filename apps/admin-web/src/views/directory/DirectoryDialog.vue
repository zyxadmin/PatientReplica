<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElButton, ElDialog, ElInput, ElSelect, ElOption, ElIcon, ElTooltip } from 'element-plus'
import 'element-plus/es/components/input/style/css'
import 'element-plus/es/components/dialog/style/css'
import {
  Close,
  OfficeBuilding,
  User,
  Delete,
  VideoPause,
  EditPen,
  Key,
  Warning,
  InfoFilled,
} from '@element-plus/icons-vue'
import PermissionSummary from './PermissionSummary.vue'
import { useAdminRead } from '@/composables/useAdminRead'
import { useAuthStore } from '@/stores/useAuthStore'
import { uncertainWrite } from '@/api/auth'
import { RequestError } from '@/utils/request'
import {
  getDetail,
  writeDirectory,
  type Kind,
  type Department,
  type Detail,
  type Action,
} from '@/api/directory'
import { formatTime } from '@/utils/localTime'
import PermissionTree from './PermissionTree.vue'

const props = defineProps<{ kind: Kind; target: string; departments: Department[] }>()
const emit = defineEmits<{ closed: []; refresh: [] }>()
const auth = useAuthStore()
const lifetime = new AbortController()
onBeforeUnmount(() => lifetime.abort())
const visible = ref(true),
  busy = ref(false),
  stale = ref(false),
  ready = ref(false)
const info = ref<Detail>()
const roles = props.kind === 'roles'
const label = roles ? '角色' : '部门'
const mode = ref<'详情' | '编辑' | '新增' | '停用' | '启用' | '删除' | '配置权限'>(
  props.target ? '详情' : '新增',
)
const name = ref(''),
  description = ref(''),
  department = ref(''),
  problem = ref('')
const codes = ref<string[]>([])
const { run, loading, error, cancel } = useAdminRead(label + '不存在，请刷新列表')
const occupied = computed(
  () =>
    info.value &&
    'member_count' in info.value &&
    !!(info.value.member_count || info.value.role_count),
)
function reset() {
  mode.value = '详情'
  stale.value = false
  problem.value = ''
  ready.value = false
}
function load() {
  if (stale.value) emit('refresh')
  reset()
  info.value = undefined
  void run(
    (signal) => getDetail(props.kind, props.target, signal),
    (data) => (info.value = data),
  )
}
onMounted(() => {
  if (props.target) load()
})
function start(action: typeof mode.value) {
  const item = info.value
  if (!item || busy.value) return
  reset()
  name.value = item.name
  description.value = item.description ?? ''
  codes.value = 'permission_codes' in item ? [...item.permission_codes] : []
  mode.value = action
}
const departmentName = computed(() => {
  const item = info.value
  if (item && 'department_id' in item)
    return props.departments.find((x) => x.id === item.department_id)?.name ?? item.department_id
  return undefined
})
const action = computed<Action | undefined>(() => {
  const title = name.value.trim(),
    note = description.value.trim() || null
  if (mode.value === '新增' || mode.value === '编辑') {
    if (!title || Array.from(title).length > 100 || Array.from(note ?? '').length > 500)
      return undefined
    if (mode.value === '新增') {
      if (roles && !department.value) return undefined
      const body = { name: title, description: note, status: 1 }
      return {
        method: 'post',
        body: roles ? { ...body, department_id: department.value, permission_codes: [] } : body,
      }
    }
  }
  const item = info.value
  if (!item) return undefined
  const { id, version } = item
  switch (mode.value) {
    case '编辑': {
      const rename = title !== item.name,
        describe = note !== (item.description || null)
      if (!rename && !describe) return undefined
      return {
        method: 'patch',
        id,
        body: {
          version,
          ...(rename ? { name: title } : {}),
          ...(describe ? { description: note } : {}),
        },
      }
    }
    case '删除':
      return occupied.value ? undefined : { method: 'delete', id, version }
    case '停用':
    case '启用':
      return { method: 'patch', id, body: { version, status: item.status ? 0 : 1 } }
    case '配置权限':
      if (ready.value && 'permission_codes' in item)
        return { method: 'put', id, body: { version, permission_codes: [...codes.value].sort() } }
  }
  return undefined
})
const messages: Record<string, string> = {
  NAME_CONFLICT: label + '名称已存在，请更换名称。',
  ROLE_IN_USE: '角色仍有关联成员，不能删除。',
  DEPARTMENT_IN_USE: '部门仍有成员或角色，不能删除。',
  INVALID_PERMISSION: '权限目录有变化。',
  PERMISSION_REQUIRED: '缺少前置权限。',
}
async function save() {
  const request = action.value
  if (!request || busy.value || stale.value || !auth.isAdmin) return
  busy.value = true
  problem.value = ''
  try {
    const data = await auth.authorized((csrf, signal) =>
      writeDirectory(
        props.kind,
        request,
        csrf,
        globalThis.AbortSignal.any([signal, lifetime.signal]),
      ),
    )
    if (lifetime.signal.aborted || !auth.isAdmin) return
    emit('refresh')
    if (!data || request.method === 'post') visible.value = false
    else {
      info.value = data
      reset()
    }
  } catch (e) {
    if (lifetime.signal.aborted || !auth.isAdmin) return
    const code = e instanceof RequestError ? e.code : ''
    if (
      uncertainWrite(e) ||
      [
        'VERSION_CONFLICT',
        'WRITE_CONFLICT',
        'INVALID_PERMISSION',
        'PERMISSION_REQUIRED',
        'ROLE_IN_USE',
        'DEPARTMENT_IN_USE',
      ].includes(code)
    ) {
      stale.value = true
      problem.value =
        (messages[code] ?? (uncertainWrite(e) ? '保存结果无法确认。' : '记录已变化。')) +
        (props.target ? '请重新加载并核对后再操作。' : '请关闭并刷新列表核对结果。')
      if (!props.target) emit('refresh')
    } else if (e instanceof RequestError)
      problem.value =
        messages[code] ??
        (e.status === 404
          ? '记录已不存在，请刷新列表。'
          : e.status === 422
            ? '请检查名称、说明及所选部门。'
            : e.message)
  } finally {
    busy.value = false
  }
}

const title = computed(() =>
  mode.value === '详情'
    ? label + '详情'
    : mode.value === '配置权限'
      ? mode.value
      : mode.value + label,
)
const confirming = computed(() => ['启用', '停用', '删除'].includes(mode.value))
const centered = computed(() => confirming.value || mode.value === '新增')
const editing = computed(() => mode.value === '新增' || mode.value === '编辑')
const nameTouched = ref(false)
const departmentTouched = ref(false)
const nameError = computed(() =>
  problem.value === messages.NAME_CONFLICT
    ? problem.value
    : nameTouched.value && !name.value.trim()
      ? '请输入' + label + '名称，不能只填写空格。'
      : '',
)
const heading = ref<globalThis.HTMLElement>()
watch(
  mode,
  (current, previous) => {
    nameTouched.value = false
    departmentTouched.value = false
    const dialog = heading.value?.closest('.el-dialog')
    dialog?.querySelector('.el-dialog__body')?.scrollTo(0, 0)
    const opener =
      current === '详情'
        ? dialog?.querySelector<globalThis.HTMLElement>(`[data-action="${previous}"]:enabled`)
        : undefined
    const target = opener ?? heading.value
    target?.focus()
  },
  { flush: 'post' },
)
function rename() {
  if (problem.value === messages.NAME_CONFLICT) problem.value = ''
}
</script>
<template>
  <ElDialog
    v-model="visible"
    append-to-body
    align-center
    class="directory-sheet directory-ui"
    :class="{ centered }"
    :modal-class="centered ? 'directory-overlay' : 'directory-overlay side'"
    :title="title"
    :width="confirming ? 460 : 580"
    :close-on-click-modal="false"
    :close-on-press-escape="!busy"
    :show-close="false"
    transition="app-fade"
    @close="cancel"
    @closed="emit('closed')"
  >
    <template #header>
      <h2 ref="heading" tabindex="-1">
        <ElIcon><component :is="confirming ? Warning : roles ? User : OfficeBuilding" /></ElIcon>
        {{ title }}
        <ElTooltip content="关闭窗口" :trigger-keys="[]"
          ><ElButton
            text
            :disabled="busy"
            :icon="Close"
            aria-label="关闭窗口"
            @click="visible = false"
        /></ElTooltip>
      </h2>
    </template>
    <p v-if="loading" role="status">正在加载详情…</p>
    <p v-else-if="error" role="alert">{{ error }} <ElButton @click="load">重试</ElButton></p>
    <template v-else>
      <fieldset :disabled="busy || stale">
        <section v-if="info" class="panel">
          <h3 v-if="mode === '详情'">基本信息</h3>
          <div class="identity">
            <ElIcon><component :is="roles ? User : OfficeBuilding" /></ElIcon>
            <strong>{{ info.name }}</strong>
            <span class="state" :class="{ active: info.status }">{{
              info.status ? '启用' : '停用'
            }}</span>
            <small>版本 {{ info.version }}</small>
          </div>
          <dl v-if="departmentName || mode === '详情'">
            <template v-if="departmentName"
              ><dt>所属部门</dt>
              <dd>{{ departmentName }}</dd></template
            >
            <template v-if="mode === '详情'">
              <dt>说明</dt>
              <dd>{{ info.description || '未填写' }}</dd>
              <dt>创建时间</dt>
              <dd>{{ formatTime(info.created_at) }}</dd>
              <dt>更新时间</dt>
              <dd>{{ formatTime(info.updated_at) }}</dd>
            </template>
          </dl>
          <p
            v-if="'invalid_permission_codes' in info && info.invalid_permission_codes.length"
            class="warning"
          >
            失效权限
            {{ info.invalid_permission_codes.join('、') }}。保存完整授权时将清理这些失效项。
          </p>
        </section>
        <section v-if="editing" class="panel">
          <h3>{{ label }}信息</h3>
          <div class="fields">
            <div v-if="roles && mode === '新增'">
              <label for="directory-parent"><b aria-hidden="true">*</b>所属部门</label>
              <ElSelect
                id="directory-parent"
                v-model="department"
                aria-label="所属部门"
                filterable
                :disabled="busy || stale"
                placeholder="请选择所属部门"
                @blur="departmentTouched = true"
              >
                <ElOption
                  v-for="d in departments"
                  :key="d.id"
                  :value="d.id"
                  :label="d.name + (d.status ? '' : '（停用）')"
                />
              </ElSelect>
              <p v-if="!departments.length" role="alert">暂无可选部门，请先检查部门列表。</p>
              <p v-else-if="departmentTouched && !department" role="alert">
                请选择角色所属的部门。
              </p>
            </div>
            <div>
              <label for="directory-name"><b aria-hidden="true">*</b>{{ label }}名称</label>
              <ElInput
                id="directory-name"
                v-model="name"
                :aria-label="label + '名称'"
                :placeholder="'请输入' + label + '名称'"
                maxlength="100"
                show-word-limit
                :disabled="busy || stale"
                :aria-invalid="!!nameError"
                @blur="nameTouched = true"
                @input="rename"
              />
              <p v-if="nameError" role="alert">{{ nameError }}</p>
            </div>
            <div class="description">
              <label for="directory-note">说明</label>
              <ElInput
                id="directory-note"
                v-model="description"
                type="textarea"
                aria-label="说明"
                :rows="4"
                maxlength="500"
                placeholder="选填"
                show-word-limit
                :disabled="busy || stale"
              />
            </div>
          </div>
          <p v-if="roles && mode === '新增'" class="hint">
            创建后可在角色详情中配置权限，默认无权限。
          </p>
        </section>
        <template v-else-if="info">
          <template v-if="mode === '详情'">
            <section v-if="'member_count' in info" class="panel">
              <h3>
                <ElIcon><User /></ElIcon>关联情况
              </h3>
              <div class="relations">
                <span
                  ><strong>{{ info.member_count }}</strong> 位成员</span
                >
                <span
                  ><strong>{{ info.role_count }}</strong> 个角色</span
                >
              </div>
            </section>
            <PermissionSummary v-else :codes="info.permission_codes" />
          </template>
          <PermissionTree v-else-if="mode === '配置权限'" v-model="codes" @ready="ready = $event" />
          <p v-else-if="mode === '删除'">确认删除{{ label }}“{{ info.name }}”？删除后无法恢复。</p>
          <p v-else-if="mode === '停用'">停用后保留已有关系，相关授权暂停生效。</p>
          <p v-else-if="mode === '启用'">启用后将按当前有效关系恢复授权。</p>
        </template>
      </fieldset>
    </template>
    <template #footer>
      <p v-if="problem && !(editing && nameError === problem)" role="alert">{{ problem }}</p>
      <p v-if="mode === '详情' && info" class="risk">
        <ElIcon><InfoFilled /></ElIcon>
        {{ occupied ? '请先移除成员和角色，停用的关联也会阻止删除。' : '删除后无法恢复。' }}
        {{ info.status ? '停用后将暂停相关授权。' : '启用后将按有效关系恢复授权。' }}
      </p>
      <div class="actions">
        <template v-if="mode === '详情'">
          <div v-if="info" class="changes">
            <ElButton
              data-action="删除"
              class="danger"
              :disabled="occupied"
              :icon="Delete"
              @click="start('删除')"
              >删除</ElButton
            >
            <ElButton
              :data-action="info.status ? '停用' : '启用'"
              :class="{ danger: info.status }"
              :icon="info.status ? VideoPause : undefined"
              @click="start(info.status ? '停用' : '启用')"
              >{{ info.status ? '停用' : '启用' }}</ElButton
            >
          </div>
          <ElButton text @click="visible = false">关闭</ElButton>
          <template v-if="info">
            <ElButton
              data-action="编辑"
              :type="roles ? 'default' : 'primary'"
              :icon="EditPen"
              @click="start('编辑')"
              >编辑</ElButton
            >
            <ElButton
              v-if="roles"
              data-action="配置权限"
              type="primary"
              :icon="Key"
              @click="start('配置权限')"
              >配置权限</ElButton
            >
          </template>
        </template>
        <template v-else>
          <ElButton :disabled="busy" @click="!target || stale ? (visible = false) : reset()">{{
            stale ? '关闭' : '取消'
          }}</ElButton>
          <ElButton v-if="stale && target" @click="load">重新加载</ElButton>
          <ElButton
            :type="mode === '删除' || mode === '停用' ? 'default' : 'primary'"
            :icon="mode === '删除' ? Delete : mode === '停用' ? VideoPause : undefined"
            :class="{ destructive: mode === '删除', danger: mode === '停用' }"
            :loading="busy"
            :disabled="stale || !action"
            @click="save"
          >
            {{ editing ? '保存' : mode === '配置权限' ? '保存授权' : '确认' + mode }}
          </ElButton>
        </template>
      </div>
    </template>
  </ElDialog>
</template>
<style scoped lang="scss">
fieldset {
  border: 0;
  margin: 0;
  padding: 0;
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
}
h2 .el-button {
  margin-left: auto;
}
h3 {
  margin-bottom: 16px;
}
.identity,
.actions,
.changes,
.relations {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.identity {
  .el-icon {
    background: var(--color-primary-soft);
    color: var(--color-action);
    font-size: 24px;
    padding: 10px;
    box-sizing: content-box;
    border-radius: var(--radius-panel);
  }
  strong {
    font-size: 18px;
    color: var(--text-primary);
    min-width: 0;
    max-width: 100%;
  }
  small {
    margin-left: auto;
    color: var(--text-secondary);
    font-size: 13px;
  }
}
dl {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 12px 24px;
  margin: 18px 0 0;
}
dt,
.hint,
.risk {
  color: var(--text-secondary);
}
dd {
  margin: 0;
  white-space: pre-wrap;
}
.relations {
  background: var(--bg-row-hover);
  padding: 16px;
  border-radius: var(--radius-control);
  span {
    flex: 1;
  }
  strong {
    color: var(--color-action);
    font-size: 20px;
  }
}
.fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}
.description {
  grid-column: 1/-1;
  max-width: 440px;
}
label {
  display: block;
  margin-bottom: 6px;
}
b,
.risk .el-icon {
  color: var(--status-danger-text);
  margin-right: 4px;
}
p {
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.hint,
.warning {
  margin-top: 12px;
  font-size: 13px;
}
.fields [role='alert'] {
  margin-top: 6px;
}
.risk {
  font-size: 13px;
}
.risk .el-icon {
  vertical-align: middle;
}
.actions {
  justify-content: flex-end;
}
p + .actions {
  margin-top: 12px;
}
.changes {
  margin-right: auto;
}
@media (max-width: 545px) {
  .fields {
    grid-template-columns: minmax(0, 1fr);
  }
  .changes {
    width: 100%;
  }
  .actions,
  .changes {
    gap: 6px;
  }
  .el-button {
    padding-inline: 10px;
  }
}
</style>
