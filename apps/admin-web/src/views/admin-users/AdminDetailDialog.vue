<script setup lang="ts">
import { ref, onMounted } from 'vue'
import MembershipEditor from './MembershipEditor.vue'
import { display } from './useDirectoryOptions'
import AdminIdentity from '../account/AdminIdentity.vue'
import { useAdminChange } from './useAdminChange'
import 'element-plus/es/components/form/style/css'
import 'element-plus/es/components/form-item/style/css'
import { ElButton, ElForm, ElFormItem, ElInput } from 'element-plus'
import AppDialog from '@/components/common/AppDialog.vue'
import { getAdmin, type AdminDetail } from '@/api/adminUsers'
import { formatTime } from './query'
import AccountStatus from './AccountStatus.vue'
import { useAdminRead } from '@/composables/useAdminRead'
const props = defineProps<{ id: string; action: 'detail' | 'edit' | 'status'; status: number }>()
const emit = defineEmits<{ closed: [changed: boolean] }>()
const visible = ref(true)
const info = ref<AdminDetail>()
const {
  memberships,
  blocked,
  mode,
  self,
  busy,
  changed,
  stale,
  error: writeError,
  errors,
  draft,
  canSave,
  start,
  save,
  reset,
} = useAdminChange(info)
const { run, loading, error, cancel } = useAdminRead()
function load() {
  const reloading = stale.value
  if (stale.value) changed.value = true
  reset()
  info.value = undefined
  void run(
    (signal) => getAdmin(props.id, signal),
    (data) => {
      info.value = data
      if (reloading) return
      if (props.action === 'status' && props.status !== data.status) {
        changed.value = true
        writeError.value = '账号状态已变化，请关闭后核对最新状态。'
      } else if (props.action !== 'detail') start(props.action)
    },
  )
}
onMounted(load)
</script>
<template>
  <AppDialog
    v-model="visible"
    :locked="busy"
    :title="
      mode === 'edit'
        ? '编辑账号'
        : mode === 'status'
          ? info?.status
            ? '停用账号'
            : '启用账号'
          : '账号详情'
    "
    :width="620"
    @close="cancel"
    @closed="emit('closed', changed)"
  >
    <p v-if="loading" role="status">正在加载详情…</p>
    <div v-else-if="error" role="alert">{{ error }} <ElButton @click="load">重试</ElButton></div>

    <template v-else-if="info && mode !== 'detail'">
      <ElForm
        v-if="mode === 'edit'"
        id="edit-account"
        label-position="top"
        :disabled="busy || stale"
        autocomplete="off"
        @submit.prevent="save"
      >
        <p>
          用户名 <strong>{{ info.username }}</strong>（不可修改）
        </p>
        <ElFormItem label="姓名" :error="errors.real_name">
          <ElInput v-model="draft.real_name" @input="errors.real_name = ''" />
        </ElFormItem>
        <ElFormItem label="手机号" :error="errors.phone">
          <ElInput v-model="draft.phone" inputmode="tel" @input="errors.phone = ''" />
        </ElFormItem>
        <ElFormItem label="邮箱" :error="errors.email">
          <ElInput
            v-model="draft.email"
            inputmode="email"
            placeholder="选填，留空清除邮箱"
            @input="errors.email = ''"
          />
        </ElFormItem>
        <AdminIdentity
          v-model="draft.is_admin"
          :self="self"
          :was-admin="info.is_admin"
          :disabled="busy || stale"
        />
        <MembershipEditor
          v-model="memberships"
          :original="info.memberships"
          :disabled="busy || stale"
          :demoting="info.is_admin && !draft.is_admin"
          @blocked="blocked = $event"
        />
      </ElForm>
      <template v-else>
        <h3>
          确认{{ info.status ? '停用' : '启用' }} {{ info.real_name }}（{{ info.username }}）？
        </h3>
        <p class="impact">
          {{
            info.status
              ? '停用后，该账号的现有会话将失效，且无法重新登录。'
              : info.is_admin
                ? '启用后，该账号可重新登录并使用管理员权限。'
                : '启用后，该账号可重新登录，按已有授权访问业务模块。'
          }}
        </p>
      </template>
      <p v-if="writeError" class="problem" role="alert">{{ writeError }}</p>
    </template>
    <div v-else-if="info" class="details num-tabular">
      <p v-if="writeError" class="problem" role="alert">{{ writeError }}</p>
      <div class="summary">
        <span class="initial" aria-hidden="true">{{ Array.from(info.real_name.trim())[0] }}</span>
        <div>
          <div class="name">
            <h3>{{ info.real_name }}</h3>
            <span class="kind">{{ info.is_admin ? '管理员' : '普通账号' }}</span>
            <AccountStatus :status="info.status" />
          </div>
          <p>用户名 {{ info.username }}</p>
        </div>
        <dl class="identifier">
          <dt>账号 ID</dt>
          <dd>{{ info.id }}</dd>
        </dl>
      </div>
      <dl class="fields">
        <div>
          <dt>手机号</dt>
          <dd>{{ info.phone }}</dd>
        </div>
        <div>
          <dt>邮箱</dt>
          <dd>{{ info.email ?? '未填写' }}</dd>
        </div>
      </dl>
      <h3 class="records">部门与角色</h3>
      <p v-if="!info.memberships.length">未分配部门</p>
      <p v-for="m in info.memberships" :key="m.department_id">
        {{ m.department_name }}{{ m.status ? '' : '（停用）' }} ·
        {{ m.roles.map(display).join('、') || '未分配角色' }}
      </p>
      <h3 class="records">账号记录</h3>
      <dl class="fields">
        <div>
          <dt>创建人</dt>
          <dd>{{ info.created_by_name ?? '未记录' }}</dd>
        </div>
        <div>
          <dt>创建人 ID</dt>
          <dd>{{ info.created_by ?? '—' }}</dd>
        </div>
      </dl>
      <dl class="fields dates">
        <div>
          <dt>创建时间</dt>
          <dd>{{ formatTime(info.created_at) }}</dd>
        </div>
        <div>
          <dt>更新时间</dt>
          <dd>{{ formatTime(info.updated_at) }}</dd>
        </div>
        <div>
          <dt>密码更新时间</dt>
          <dd>{{ formatTime(info.password_updated_at) }}</dd>
        </div>
      </dl>
    </div>
    <template #footer>
      <template v-if="mode === 'detail'">
        <ElButton @click="visible = false">关闭</ElButton>
      </template>
      <template v-else>
        <ElButton :disabled="busy" @click="visible = false">{{ stale ? '关闭' : '取消' }}</ElButton>
        <ElButton v-if="stale" type="primary" @click="load">重新加载</ElButton>
        <ElButton type="primary" :disabled="!canSave" :loading="busy" @click="save">{{
          mode === 'edit' ? '保存' : info?.status ? '确认停用' : '确认启用'
        }}</ElButton>
      </template>
    </template>
  </AppDialog>
</template>
<style scoped lang="scss">
.impact,
.problem {
  margin-top: 14px;
  line-height: 1.6;
}
.problem {
  color: var(--status-danger-text);
}
.kind {
  font-size: 13px;
  color: var(--text-secondary);
}
.details {
  display: grid;
  gap: 18px;
  color: var(--text-primary);
}
.summary {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 12px;
  p {
    margin-top: 2px;
    font-size: 13px;
    color: var(--text-secondary);
  }
}
.initial {
  display: grid;
  place-items: center;
  width: 48px;
  height: 48px;
  border-radius: 50%;
  background: var(--color-primary-soft);
  color: var(--color-action);
  border: 1px solid var(--border-highlight);
  font-weight: 600;
  font-size: 20px;
}
.name {
  display: flex;
  align-items: center;
  gap: 6px 10px;
  flex-wrap: wrap;
}
h3,
dl,
dd {
  margin: 0;
}
h3 {
  font-size: 18px;
  font-weight: 600;
}
.identifier {
  text-align: right;
}
.records {
  border-top: 1px solid var(--border-default);
  padding-top: 16px;
  font-size: 15px;
}
.fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}
.dates {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}
dt {
  margin-bottom: 4px;
  font-size: 12px;
  color: var(--text-muted);
}
@media (max-width: 600px) {
  .summary {
    grid-template-columns: auto minmax(0, 1fr);
  }
  .identifier {
    grid-column: 1 / -1;
    text-align: left;
  }
  .details,
  .fields {
    gap: 12px;
    grid-template-columns: minmax(0, 1fr);
  }
  .identifier,
  .fields > div {
    display: grid;
    grid-template-columns: 6em minmax(0, 1fr);
    gap: 8px;
  }
  dt {
    margin: 0;
    line-height: 21px;
  }
}
</style>
