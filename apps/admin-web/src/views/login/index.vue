<script setup lang="ts">
import { nextTick, reactive, ref, useTemplateRef } from 'vue'
import { ElButton, ElForm, ElFormItem, ElIcon, ElInput } from 'element-plus'
import { Hide, Lock, RefreshRight, Right, User, View } from '@element-plus/icons-vue'
import 'element-plus/es/components/form/style/css'
import 'element-plus/es/components/form-item/style/css'
import 'element-plus/es/components/input/style/css'
import PatientStory from './PatientStory.vue'

import { useRouter } from 'vue-router'
import { expiredNotice, useAuthStore } from '@/stores/useAuthStore'
import SessionExpired from './SessionExpired.vue'
import { authApi, explain } from '@/api/auth'
import { useCaptcha } from '@/composables/useCaptcha'
const auth = useAuthStore()
const router = useRouter()
const busy = ref(false)
const form = useTemplateRef('form')
const captchaInput = useTemplateRef('captchaInput')
const draft = reactive({ account: '', password: '', code: '' })
const reveal = ref(false)
const expired = ref(auth.notice === expiredNotice)
const notice = ref(expired.value ? '' : auth.notice)
const accountInput = useTemplateRef('accountInput')
async function proceed() {
  expired.value = false
  await nextTick()
  accountInput.value?.focus()
  if (!image.value && !locked.value) void refresh()
}
auth.notice = ''
const { image, loading, locked, issue, refresh, valid, signal, limit } = useCaptcha(
  authApi.loginImage,
  () => {
    draft.code = ''
    form.value?.clearValidate('code')
  },
)
async function reload() {
  notice.value = ''
  await refresh()
  captchaInput.value?.focus()
}
async function submit() {
  if (busy.value || !valid()) return
  busy.value = true
  try {
    if (!(await form.value?.validate().catch(() => false)) || !image.value) return
    const identity = await authApi.login(
      {
        username: draft.account.trim(),
        password: draft.password,
        captcha_id: image.value.captcha_id,
        captcha_code: draft.code.trim(),
      },
      signal,
    )
    if (signal.aborted) return
    draft.password = ''
    // 登录成功已消费验证码。若权限请求立即失效，原登录页会继续使用。
    draft.code = ''
    image.value = undefined
    auth.accept(identity)
    if (auth.user) await router.replace({ name: 'home' })
    if (auth.notice === expiredNotice) {
      expired.value = true
      auth.notice = ''
    }
  } catch (error) {
    if (signal.aborted) return
    notice.value = explain(error)
    if (!limit(error)) await refresh()
    captchaInput.value?.focus()
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <main class="login">
    <SessionExpired v-if="expired" @proceed="proceed" />
    <PatientStory class="visual" />
    <section class="access" aria-labelledby="login-title">
      <div class="content">
        <div class="identity">
          <svg viewBox="0 0 32 32" aria-hidden="true">
            <rect width="32" height="32" rx="9" fill="var(--color-primary)" />
            <path
              d="M5 17h6l3-9 4 16 3-10 2 3h4"
              fill="none"
              stroke="var(--text-on-action)"
              stroke-width="2.2"
              stroke-linecap="round"
              stroke-linejoin="round"
            />
          </svg>
          <div><strong>PatientReplica</strong>管理后台</div>
        </div>
        <h1 id="login-title">欢迎登录</h1>
        <p>请使用用户名和密码登录管理后台</p>

        <ElForm
          ref="form"
          :model="draft"
          label-position="top"
          hide-required-asterisk
          size="large"
          autocomplete="off"
          @submit.prevent="submit"
          @input="notice = ''"
        >
          <ElFormItem
            label="用户名"
            prop="account"
            for="account"
            :rules="{ required: true, whitespace: true, message: '请输入用户名' }"
          >
            <ElInput
              id="account"
              ref="accountInput"
              v-model="draft.account"
              :prefix-icon="User"
              placeholder="请输入用户名"
            />
          </ElFormItem>
          <ElFormItem
            label="密码"
            prop="password"
            for="password"
            :rules="{ required: true, message: '请输入密码' }"
          >
            <ElInput
              id="password"
              v-model="draft.password"
              :prefix-icon="Lock"
              :type="reveal ? 'text' : 'password'"
              placeholder="请输入密码"
              autocomplete="off"
            >
              <template #suffix>
                <button
                  type="button"
                  :aria-label="reveal ? '隐藏密码' : '显示密码'"
                  @click="reveal = !reveal"
                >
                  <ElIcon><View v-if="reveal" /><Hide v-else /></ElIcon>
                </button>
              </template>
            </ElInput>
          </ElFormItem>
          <ElFormItem
            label="图形验证码"
            prop="code"
            for="code"
            :rules="{
              required: true,
              pattern: /^[A-Za-z0-9]{5}$/,
              message: draft.code ? '请输入 5 位字母或数字' : '请输入图形验证码',
            }"
          >
            <div class="captcha">
              <ElInput
                id="code"
                ref="captchaInput"
                v-model="draft.code"
                placeholder="请输入验证码"
                autocomplete="off"
                spellcheck="false"
              >
                <template #prefix>
                  <svg
                    width="19"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.7"
                    aria-hidden="true"
                  >
                    <path d="M3 6 12 2l9 4v6q0 6-9 10-9-4-9-10zM8 12l3 3 5-6" />
                  </svg>
                </template>
              </ElInput>
              <button
                type="button"
                aria-label="刷新图形验证码"
                :disabled="busy || loading || locked"
                @click="reload"
              >
                <img
                  v-if="image"
                  alt="登录验证码"
                  :src="'data:image/png;base64,' + image.image_base64"
                />
                <span v-else>{{ loading ? '加载中' : '刷新' }}</span>
                <ElIcon><RefreshRight /></ElIcon>
              </button>
            </div>
          </ElFormItem>
          <ElButton
            class="submit"
            :loading="busy"
            :disabled="busy || !image"
            type="primary"
            native-type="submit"
            >立即登录<ElIcon><Right /></ElIcon
          ></ElButton>
          <p role="status">{{ issue || notice }}</p>
        </ElForm>
      </div>
    </section>
  </main>
</template>

<style scoped lang="scss">
.login {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  min-height: 100dvh;
}
.access {
  --ice-blue: color-mix(in srgb, var(--color-primary) 18%, var(--bg-surface));
  --mist: color-mix(in srgb, var(--color-primary) 7%, var(--bg-surface));
  background:
    radial-gradient(ellipse 92% 74% at 107% -8%, var(--ice-blue), transparent 94%),
    radial-gradient(ellipse 90% 70% at 96% 109%, var(--ice-blue), transparent 96%),
    linear-gradient(155deg, var(--mist), var(--bg-surface) 40%, var(--mist));
  display: grid;
  place-items: center;
  padding: 36px 8%;
  color: var(--text-secondary);
  font-size: clamp(16px, 1.25vw, 21px);
}
.content {
  width: min(100%, 34vw, 580px);
  min-width: min(100%, 390px);
}
.identity {
  display: flex;
  gap: 1em;
  align-items: center;
  line-height: 1.28;
  svg {
    width: 3.6em;
  }
  strong {
    display: block;
    font-weight: 750;
    font-size: 1.8em;
    letter-spacing: -0.045em;
    color: var(--text-primary);
  }
}
h1 {
  margin-top: clamp(26px, 5vh, 60px);
  font-size: 2.1em;
  font-weight: 700;
}
.el-form {
  --control-height: clamp(44px, 5.8vh, 56px);
  margin-top: clamp(26px, 4.5vh, 52px);
  position: relative;
}
.el-form-item {
  margin-bottom: clamp(24px, 3.1vh, 36px);
  :deep(.el-form-item__label) {
    line-height: 1.45;
    font-size: clamp(15px, 1.25vw, 21px);
    font-weight: 600;
    color: var(--text-primary);
  }
  :deep(.el-form-item__content) {
    min-width: 0;
  }
  :deep(.el-form-item__error) {
    color: var(--status-danger-text);
  }
}
.el-input {
  height: var(--control-height);
  font-size: clamp(15px, 1.12vw, 19px);
  --el-input-border-color: color-mix(in srgb, var(--text-muted) 55%, var(--bg-surface));
  --el-input-border-radius: var(--radius-control);
  --el-input-icon-color: var(--text-muted);
}
button:not(.submit) {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 0;
  border: 0;
  border-radius: var(--radius-control);
  background: transparent;
  color: inherit;
  cursor: pointer;
  min-height: 36px;
  font-size: 20px;
  &:hover {
    color: var(--color-action-hover);
  }
}
.captcha {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  width: 100%;
  gap: 12px;
  button {
    gap: 12px;
    color: var(--color-action);
    font-size: 1.6rem;
  }
  button > img {
    width: clamp(110px, 10.8vw, 182px);
    height: var(--control-height);
    border-radius: var(--radius-control);
    background: color-mix(in srgb, var(--color-primary) 14%, var(--bg-surface));
    object-fit: contain;
  }
}
.submit {
  position: relative;
  margin-top: 10px;
  width: 100%;
  height: calc(var(--control-height) + 8px);
  font-size: 1.1em;
  font-weight: 600;
  .el-icon {
    position: absolute;
    right: 18px;
    font-size: 1.4em;
  }
}
[role='status'] {
  position: absolute;
  top: calc(100% + 8px);
  font-size: 14px;
  color: var(--color-action);
}
@media (max-width: 991px) {
  .login {
    grid-template-columns: minmax(0, 1fr);
  }
  .visual {
    display: none;
  }
  .access {
    padding: 32px 24px 60px;
    grid-template-columns: minmax(0, 1fr);
  }
  .content {
    width: min(100%, 440px);
  }
}
@media (max-width: 400px) {
  .access {
    padding-inline: 16px;
  }
  .captcha,
  .captcha button {
    gap: 6px;
  }
  .captcha button > img {
    width: 96px;
  }
  .captcha :deep(.el-input__prefix) {
    display: none;
  }
}
</style>
