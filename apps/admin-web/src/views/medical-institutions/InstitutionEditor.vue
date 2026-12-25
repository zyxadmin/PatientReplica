<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, nextTick, ref, useTemplateRef } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { ElDrawer, ElButton, ElInput, ElOption, ElSelect, ElSwitch } from 'element-plus'
import 'element-plus/es/components/drawer/style/css'
import 'element-plus/es/components/switch/style/css'
import AppDialog from '@/components/common/AppDialog.vue'
import { useAdminRead } from '@/composables/useAdminRead'
import { RequestNotStarted, useAuthStore } from '@/stores/useAuthStore'
import { RequestError } from '@/utils/request'
import {
  createInstitution,
  getInstitution,
  nextCode,
  updateInstitution,
  type InstitutionDetail,
} from '@/api/medicalInstitutions'
import {
  changes,
  createBody,
  disabledMessage,
  draftOf,
  grades,
  types,
  validPhone,
  writeError,
} from './institution'
import { regions } from './regions'
import InstitutionStatus from './InstitutionStatus.vue'

const props = defineProps<{ id?: string }>()
const emit = defineEmits<{ closed: []; saved: [code: string]; stale: [] }>()
const auth = useAuthStore()
const visible = ref(true)
const discard = ref(false)
const saving = ref(false)
const unconfirmed = ref(false)
const locked = computed(() => saving.value || unconfirmed.value)
const blocked = ref(false)
const message = ref('')
const original = ref<InstitutionDetail>()
const code = ref('')
const draft = ref(draftOf())
const cities = computed(() =>
  Object.hasOwn(regions, draft.value.province) ? regions[draft.value.province] : [],
)
const dirty = computed(
  () => JSON.stringify(draft.value) !== JSON.stringify(draftOf(original.value)),
)
const fieldErrors = ref<{ name?: string; type?: string; phone?: string }>({})
const nameInput = useTemplateRef('nameInput')
const typeInput = useTemplateRef('typeInput')
const phoneInput = useTemplateRef('phoneInput')
const { run, error, loading, cancel } = useAdminRead('医疗机构不存在')
const lifetime = new AbortController()
onBeforeUnmount(() => lifetime.abort())
onBeforeRouteLeave(
  () =>
    !auth.user ||
    !visible.value ||
    (!saving.value && (!dirty.value || globalThis.confirm('放弃未保存的医疗机构资料并离开？'))),
)

async function load() {
  const id = props.id
  if (id) {
    await run(
      (signal) => getInstitution(id, signal),
      (info) => {
        original.value = info
        draft.value = draftOf(info)
        code.value = info.institution_code
        if (info.status === 0) blocked.value = true
      },
    )
  } else
    await run(nextCode, (value) => {
      code.value = value
    })
  await nextTick()
  nameInput.value?.focus()
}
onMounted(load)
function close() {
  if (saving.value) return
  if (dirty.value) discard.value = true
  else visible.value = false
}
function leave() {
  discard.value = false
  visible.value = false
}
function closed() {
  if (blocked.value || unconfirmed.value) emit('stale')
  emit('closed')
}

async function save() {
  if (locked.value || blocked.value || !code.value || !visible.value) return
  const value = draft.value
  message.value = ''
  fieldErrors.value = {
    name: !value.institution_name.trim() ? '请输入机构名称' : undefined,
    type: !value.institution_type ? '请选择机构类型' : undefined,
    phone: validPhone(value.contact_phone) ? undefined : '请输入完整的手机号或座机，可含区号和分机',
  }
  const body = createBody(value)
  if (!body || fieldErrors.value.phone) {
    const target = fieldErrors.value.name
      ? nameInput
      : fieldErrors.value.type
        ? typeInput
        : phoneInput
    await nextTick()
    target.value?.focus()
    return
  }
  const info = original.value
  const patch = info ? changes(body, info) : undefined
  if (patch && !Object.keys(patch).length) {
    message.value = '资料没有变化，无需保存'
    return
  }
  saving.value = true
  try {
    const saved = await auth.authorized((csrf, session) => {
      const signal = globalThis.AbortSignal.any([session, lifetime.signal])
      return info && patch
        ? updateInstitution(info.id, patch, csrf, signal)
        : createInstitution(body, csrf, signal)
    })
    if (lifetime.signal.aborted) return
    visible.value = false
    emit('saved', saved.institution_code)
  } catch (e) {
    if (lifetime.signal.aborted || !auth.user) return
    if (e instanceof RequestNotStarted) message.value = e.message
    else if (
      !(e instanceof RequestError) ||
      !e.status ||
      e.status >= 500 ||
      e.status === 408 ||
      e.code === 'INVALID_RESPONSE'
    ) {
      unconfirmed.value = true
      message.value = auth.canReadInstitutions
        ? '保存结果无法确认，请关闭后核对列表和详情，避免重复提交。'
        : '保存结果无法确认，请联系管理员核对，避免重复提交。'
    } else if (e.code === 'INSTITUTION_NAME_CONFLICT') {
      fieldErrors.value.name = '机构名称已存在，请使用其他名称'
    } else if (e.code === 'INSTITUTION_DISABLED') blocked.value = true
    else message.value = writeError(e)
  } finally {
    saving.value = false
  }
  if (fieldErrors.value.name) {
    await nextTick()
    nameInput.value?.focus()
  }
}
</script>
<template>
  <ElDrawer
    v-model="visible"
    append-to-body
    size="min(580px,100vw)"
    :title="id ? '编辑医疗机构' : '新增医疗机构'"
    :before-close="close"
    :show-close="!saving"
    :close-on-click-modal="false"
    :close-on-press-escape="!saving && !discard"
    @close="cancel"
    @closed="closed"
  >
    <template #header
      ><h2>{{ id ? '编辑医疗机构' : '新增医疗机构' }}</h2></template
    >
    <p v-if="loading" role="status">{{ id ? '正在加载机构资料…' : '正在获取机构编码…' }}</p>
    <div v-else-if="error" role="alert">{{ error }} <ElButton @click="load">重试</ElButton></div>
    <p v-else-if="blocked" role="alert">{{ disabledMessage }}</p>
    <form v-else-if="code" id="institution-form" autocomplete="off" @submit.prevent="save">
      <h3>基本信息</h3>
      <div class="fields">
        <div>
          <label for="mi-code">机构编码</label
          ><ElInput id="mi-code" :model-value="code" readonly /><small v-if="!id"
            >预生成编码，以保存结果为准</small
          >
        </div>
        <div>
          <label for="mi-name" class="required">机构名称</label>
          <ElInput
            id="mi-name"
            ref="nameInput"
            v-model="draft.institution_name"
            maxlength="128"
            :disabled="locked"
            aria-required="true"
            placeholder="请输入机构全称"
            @input="fieldErrors.name = undefined"
          />
          <small v-if="fieldErrors.name" role="alert">{{ fieldErrors.name }}</small>
        </div>
        <div>
          <label class="required" for="mi-type">机构类型</label>
          <ElSelect
            id="mi-type"
            ref="typeInput"
            v-model="draft.institution_type"
            aria-label="机构类型"
            :disabled="locked"
            placeholder="请选择机构类型"
            @change="fieldErrors.type = undefined"
          >
            <ElOption
              v-for="(label, key) in types"
              :key="key"
              :value="Number(key)"
              :label="label"
            /> </ElSelect
          ><small v-if="fieldErrors.type" role="alert">{{ fieldErrors.type }}</small>
        </div>
        <div>
          <label for="mi-grade">医院等级</label>
          <ElSelect
            id="mi-grade"
            v-model="draft.hospital_grade"
            aria-label="医院等级"
            :disabled="locked"
            clearable
            :value-on-clear="null"
            placeholder="请选择医院等级"
          >
            <ElOption
              v-for="(label, key) in grades"
              :key="key"
              :value="Number(key)"
              :label="label"
            />
          </ElSelect>
        </div>
        <div>
          <label for="mi-province">省份</label>
          <ElSelect
            id="mi-province"
            v-model="draft.province"
            aria-label="省份"
            filterable
            clearable
            :value-on-clear="''"
            :disabled="locked"
            placeholder="请选择省份"
            @change="draft.city = ''"
          >
            <ElOption v-for="province in Object.keys(regions)" :key="province" :value="province" />
          </ElSelect>
        </div>
        <div>
          <label for="mi-city">城市</label>
          <ElSelect
            id="mi-city"
            v-model="draft.city"
            aria-label="城市"
            filterable
            clearable
            :value-on-clear="''"
            :disabled="locked || (!draft.province && !draft.city)"
            placeholder="请选择城市"
          >
            <ElOption v-for="city in cities" :key="city" :value="city" />
          </ElSelect>
        </div>
      </div>
      <h3>联系信息</h3>
      <div class="fields">
        <div>
          <label for="mi-contact">联系人</label
          ><ElInput
            id="mi-contact"
            v-model="draft.contact_name"
            :disabled="locked"
            maxlength="64"
            placeholder="请输入联系人姓名"
          />
        </div>
        <div>
          <label for="mi-phone">联系电话</label>
          <ElInput
            id="mi-phone"
            ref="phoneInput"
            v-model="draft.contact_phone"
            :disabled="locked"
            maxlength="32"
            placeholder="手机号或座机，可含分机"
            @input="fieldErrors.phone = undefined"
          />
          <small v-if="fieldErrors.phone" role="alert">{{ fieldErrors.phone }}</small>
        </div>
      </div>
      <h3>其他信息</h3>
      <div class="state">
        机构状态
        <InstitutionStatus v-if="id" :status="draft.status" />
        <template v-else
          ><ElSwitch
            v-model="draft.status"
            :active-value="1"
            :inactive-value="0"
            :disabled="locked"
            aria-label="机构状态"
            @keydown.space.prevent
            @keyup.space.prevent="!locked && (draft.status = draft.status === 1 ? 0 : 1)"
          />{{ draft.status ? '启用' : '停用' }}</template
        >
      </div>
      <label for="mi-remark">备注</label>
      <ElInput
        id="mi-remark"
        type="textarea"
        v-model="draft.remark"
        :disabled="locked"
        :rows="4"
        maxlength="255"
        show-word-limit
        placeholder="请输入备注"
      />
    </form>
    <template #footer>
      <div class="footer">
        <p v-if="message" role="alert">{{ message }}</p>
        <ElButton :disabled="saving" @click="close">{{ blocked ? '关闭' : '取消' }}</ElButton>
        <ElButton
          v-if="code && !blocked"
          type="primary"
          native-type="submit"
          form="institution-form"
          :loading="saving"
          :disabled="unconfirmed"
          >保存</ElButton
        >
      </div>
    </template>
  </ElDrawer>
  <AppDialog v-model="discard" title="放弃修改？">
    <p>关闭后将丢失未保存的医疗机构资料。</p>
    <template #footer
      ><ElButton @click="discard = false">继续填写</ElButton
      ><ElButton type="primary" @click="leave">放弃修改</ElButton></template
    >
  </AppDialog>
</template>
<style scoped lang="scss">
form {
  container-type: inline-size;
}
h3 {
  margin: 0 0 14px;
  color: var(--text-primary);
  font-size: 15px;
  font-weight: 600;
  &:not(:first-child) {
    border-top: 1px solid var(--border-default);
    margin-top: 20px;
    padding-top: 18px;
  }
}
.fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}
label,
small {
  display: block;
}
label,
.state {
  margin-bottom: 6px;
  color: var(--text-body);
  font-size: 13px;
}
.required::before {
  content: '* ';
  color: var(--status-danger-text);
}
small {
  margin-top: 4px;
  color: var(--text-muted);
  font-size: 12px;
}
.state,
.footer {
  display: flex;
  align-items: center;
  gap: 10px;
}
.state {
  margin-bottom: 12px;
}
.footer {
  justify-content: flex-end;
  flex-wrap: wrap;
  border-top: 1px solid var(--border-default);
  padding-top: 16px;
}
.footer :deep(.el-button) {
  margin: 0;
  min-height: 36px;
  min-width: 80px;
}
[role='alert'] {
  color: var(--status-danger-text);
}
.footer p {
  flex: 1 0 min(100%, 240px);
  text-align: left;
  font-size: 13px;
}
form :deep(.el-input__wrapper),
form :deep(.el-select__wrapper) {
  min-height: 36px;
}
form :deep(.el-input__wrapper:has(input[readonly])) {
  background: var(--bg-subtle);
}
@container (max-width:420px) {
  .fields {
    grid-template-columns: 1fr;
  }
}
</style>
