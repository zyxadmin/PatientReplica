<script setup lang="ts">
import { watch, reactive, ref, useTemplateRef, nextTick } from 'vue'
import AppDialog from '@/components/common/AppDialog.vue'
import MembershipEditor from '../admin-users/MembershipEditor.vue'
import type { Membership } from '@/api/directory'
import AdminIdentity from './AdminIdentity.vue'
import AppCallout from '@/components/common/AppCallout.vue'
import { ElForm, ElFormItem, ElInput, ElButton, ElIcon } from 'element-plus'
import {
  CopyDocument,
  RefreshRight,
  User,
  Postcard,
  Iphone,
  Message,
  Key,
} from '@element-plus/icons-vue'

import { useAuthStore } from '@/stores/useAuthStore'
import { authApi, explain, needsAccountCheck } from '@/api/auth'
import { RequestError } from '@/utils/request'
import { useCaptcha } from '@/composables/useCaptcha'
const memberships = ref<Membership[]>([])
const blocked = ref(false)
const auth = useAuthStore()
const busy = ref(false)
defineEmits<{ closed: [created: boolean] }>()
const visible = ref(true)
const form = useTemplateRef('form')
const codeInput = useTemplateRef('codeInput')
const result = useTemplateRef('result')
const needsCheck = ref(false)
const fields = reactive({ admin: false, account: '', person: '', mobile: '', mail: '', code: '' })
const problem = useTemplateRef('problem')
const error = ref('')
const conflict = ref('')
const password = ref('')
const username = ref('')
const feedback = ref('')
const { image, loading, issue, locked, refresh, valid, limit } = useCaptcha(
  (signal) =>
    auth.authorized((csrf, session) =>
      authApi.signupImage(csrf, globalThis.AbortSignal.any([signal, session])),
    ),
  () => {
    fields.code = ''
    form.value?.clearValidate('code')
  },
)
// 首次验证码确认会话有效后再加载选项，换码时保留归属草稿。
const canAssign = ref(false)
watch(
  image,
  (value) => {
    if (value) canAssign.value = true
  },
  { once: true },
)
async function reload() {
  error.value = ''
  await refresh()
  codeInput.value?.focus()
}
async function submit() {
  if (
    blocked.value ||
    !auth.isAdmin ||
    needsCheck.value ||
    busy.value ||
    password.value ||
    !valid()
  )
    return
  busy.value = true
  error.value = ''
  conflict.value = ''
  try {
    if (!(await form.value?.validate().catch(() => false)) || !image.value) return
    const captchaId = image.value.captcha_id
    const data = await auth.authorized((csrf, signal) =>
      authApi.create(
        {
          is_admin: fields.admin,
          memberships: memberships.value.length ? memberships.value : undefined,
          username: fields.account.trim(),
          real_name: fields.person.trim(),
          phone: fields.mobile.trim(),
          email: fields.mail.trim() || undefined,
          captcha_id: captchaId,
          captcha_code: fields.code.trim(),
        },
        csrf,
        signal,
      ),
    )
    password.value = data.initial_password
    username.value = data.username
    await nextTick()
    result.value?.focus()
  } catch (e) {
    if (
      e instanceof RequestError &&
      ['USERNAME_CONFLICT', 'PHONE_CONFLICT', 'EMAIL_CONFLICT'].includes(e.code)
    )
      conflict.value = e.code
    else error.value = explain(e, '开户')
    needsCheck.value = needsAccountCheck(e)
    if (needsCheck.value) {
      image.value = undefined
      fields.code = ''
      await nextTick()
      problem.value?.focus()
    } else if (!limit(e) && auth.isAdmin) await refresh()
  } finally {
    busy.value = false
  }
}
async function copy(label: string, value: string) {
  try {
    await globalThis.navigator.clipboard.writeText(value)
    feedback.value = label + '已复制'
  } catch {
    feedback.value = '复制失败，请选中文字手动复制'
  }
}
</script>
<template>
  <AppDialog
    v-model="visible"
    :title="password ? '账号创建成功' : '新增账号'"
    :success="!!password"
    :width="password ? 480 : 500"
    :locked="!!password || busy"
    @closed="$emit('closed', !!password)"
  >
    <ElForm
      v-if="!password"
      ref="form"
      id="create-account"
      :model="fields"
      :disabled="busy || needsCheck"
      label-position="top"
      autocomplete="off"
      @submit.prevent="submit"
    >
      <ElFormItem
        prop="account"
        :error="conflict === 'USERNAME_CONFLICT' ? '用户名已被使用' : ''"
        label="用户名"
        :rules="[
          { required: true, message: '请输入用户名' },
          {
            pattern: /^[a-zA-Z0-9_]{4,30}$/,
            message: '请输入 4 至 30 位英文字母、数字或下划线',
            trigger: 'blur',
          },
        ]"
      >
        <ElInput v-model="fields.account" :prefix-icon="User" placeholder="请输入用户名" />
      </ElFormItem>
      <ElFormItem
        prop="person"
        label="姓名"
        :rules="[
          { required: true, whitespace: true, message: '请输入姓名' },
          { max: 50, message: '姓名最多 50 个字符' },
        ]"
      >
        <ElInput v-model="fields.person" :prefix-icon="Postcard" placeholder="请输入姓名" />
      </ElFormItem>
      <ElFormItem
        prop="mobile"
        :error="conflict === 'PHONE_CONFLICT' ? '手机号已被使用' : ''"
        label="手机号"
        :rules="{
          required: true,
          pattern: /^1[3-9][0-9]{9}$/,
          message: '请输入 11 位大陆手机号',
          trigger: 'blur',
        }"
      >
        <ElInput
          v-model="fields.mobile"
          :prefix-icon="Iphone"
          inputmode="numeric"
          placeholder="请输入 11 位手机号"
        />
      </ElFormItem>
      <ElFormItem
        prop="mail"
        :error="conflict === 'EMAIL_CONFLICT' ? '邮箱已被使用' : ''"
        label="邮箱（选填）"
        :rules="{ type: 'email', message: '请输入有效的邮箱地址', trigger: 'blur' }"
      >
        <ElInput v-model="fields.mail" :prefix-icon="Message" placeholder="请输入邮箱" />
      </ElFormItem>
      <MembershipEditor
        v-if="canAssign"
        class="full-row"
        v-model="memberships"
        :disabled="busy || needsCheck"
        @blocked="blocked = $event"
      />
      <AdminIdentity v-model="fields.admin" class="full-row" :disabled="busy || needsCheck" />
      <ElFormItem
        prop="code"
        class="full-row"
        label="图形验证码"
        for="signup-code"
        :rules="{
          required: true,
          pattern: /^[a-zA-Z0-9]{5}$/,
          message: '请输入 5 位字母或数字',
          trigger: 'blur',
        }"
      >
        <div class="captcha">
          <ElInput
            id="signup-code"
            :prefix-icon="Key"
            ref="codeInput"
            v-model="fields.code"
            placeholder="请输入验证码"
            @input="error = ''"
          />
          <button
            aria-label="刷新开户验证码"
            type="button"
            :disabled="loading || locked || busy || needsCheck"
            @click="reload"
          >
            <img
              v-if="image"
              alt="开户验证码"
              :src="'data:image/png;base64,' + image.image_base64"
            />
            <span v-else>{{ loading ? '加载中' : '刷新' }}</span>
            <ElIcon><RefreshRight /></ElIcon>
          </button>
        </div>
      </ElFormItem>
      <AppCallout class="full-row">初始密码由系统自动生成。</AppCallout>
      <p v-if="error || issue" ref="problem" tabindex="-1" class="full-row" role="alert">
        {{ error || issue }}
      </p>
    </ElForm>
    <div v-else ref="result" tabindex="-1" class="result">
      <AppCallout warning>初始密码仅显示一次，关闭后无法再次查看。</AppCallout>
      <div class="credentials">
        <div
          v-for="[label, value] in [
            ['用户名', username],
            ['初始密码', password],
          ] as const"
          :key="label"
          class="credential"
        >
          <strong>{{ label }}</strong>
          <div>
            <code>{{ value }}</code><ElButton
              link
              type="primary"
              :aria-label="'复制' + label"
              @click="copy(label, value)"
              ><ElIcon><CopyDocument /></ElIcon
            ></ElButton>
          </div>
        </div>
      </div>
      <p role="status">{{ feedback }}</p>
      <p class="note">请将用户名和初始密码安全地交给新用户。</p>
    </div>
    <template #footer>
      <template v-if="password"
        ><ElButton @click="visible = false">我已保存，关闭</ElButton>
        <ElButton
          type="primary"
          :icon="CopyDocument"
          @click="copy('账号与密码', '用户名：' + username + '\n初始密码：' + password)"
          >一键复制账号与密码</ElButton
        ></template
      >
      <template v-else
        ><ElButton :disabled="busy" @click="visible = false">取消</ElButton
        ><ElButton
          type="primary"
          :disabled="blocked || !image || busy || needsCheck"
          :loading="busy"
          form="create-account"
          native-type="submit"
          >创建账号</ElButton
        ></template
      >
    </template>
  </AppDialog>
</template>

<style scoped lang="scss">
@media (min-width: 541px) {
  #create-account {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .full-row {
    grid-column: 1/-1;
  }
}
.captcha {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 8px;
  width: 100%;
  button {
    display: flex;
    height: 40px;
    align-items: center;
    gap: 6px;
    border: 0;
    padding: 0;
    background: transparent;
    color: var(--color-action);
    cursor: pointer;
  }
  img {
    height: 40px;
    width: clamp(84px, 24vw, 116px);
    border-radius: 8px;
    background: var(--color-primary-soft);
  }
  .el-icon {
    width: 40px;
    height: 40px;
    border-radius: 8px;
    border: 1px solid var(--modal-line);
    font-size: 18px;
  }
  button:hover .el-icon {
    background: var(--color-primary-soft);
  }
  @media (max-width: 380px) {
    gap: 4px;
    button {
      gap: 4px;
    }
    .el-icon {
      width: 28px;
    }
  }
}
.result {
  outline: none;
}
.credentials {
  margin: 16px 0;
  padding: 14px 16px;
  border: 1px solid var(--modal-line);
  border-radius: 8px;
  background: var(--bg-row-hover);
}
.credential + .credential {
  margin-top: 10px;
  padding-top: 12px;
  border-top: 1px solid var(--modal-line);
}
.credential div {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  align-items: center;
}
strong,
.note {
  font-size: 13px;
  color: var(--modal-muted);
  font-weight: 400;
}
code {
  font-size: 16px;
  color: var(--text-primary);
  user-select: all;
}
.credential .el-icon {
  font-size: 18px;
}
[role='status'] {
  color: var(--color-action);
  margin-bottom: 8px;
}
</style>
