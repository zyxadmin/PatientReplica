<script setup lang="ts">
import AppCallout from '@/components/common/AppCallout.vue'
import PasswordStrength from '@/components/common/PasswordStrength.vue'
import { Lock } from '@element-plus/icons-vue'
import { computed, reactive, ref, useTemplateRef } from 'vue'
import { ElForm, ElFormItem, ElInput } from 'element-plus'

import { useAuthStore } from '@/stores/useAuthStore'
import { authApi, explain } from '@/api/auth'
const busy = defineModel<boolean>('busy', { required: true })

const auth = useAuthStore()
const errorText = ref('')
const form = useTemplateRef('form')
const fields = reactive({ current: '', next: '', repeat: '' })
const types = computed(
  () =>
    [/[A-Z]/, /[a-z]/, /[0-9]/, /[!-/:-@[-`{-~]/].filter((type) => type.test(fields.next)).length,
)
function checkStrength() {
  const value = fields.next
  if (Array.from(value).length > 128 || /\p{Cc}/u.test(value))
    return new Error('最多 128 位，不能含控制字符')
  if (value === fields.current) return new Error('新密码不能与当前密码相同')
  if (Array.from(value).length < 8 || types.value < 3)
    return new Error('至少 8 位，且需包含下列四类中的三类')
  return true
}
async function submit() {
  if (busy.value) return
  busy.value = true
  errorText.value = ''
  try {
    if (!(await form.value?.validate().catch(() => false))) return
    await auth.authorized((csrf, signal) =>
      authApi.change({ current_password: fields.current, new_password: fields.next }, csrf, signal),
    )
    auth.reset('密码已修改，请使用新密码重新登录。')
  } catch (error) {
    errorText.value = explain(error, '改密')
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <ElForm
    ref="form"
    id="change-password"
    :model="fields"
    label-position="top"
    hide-required-asterisk
    size="large"
    autocomplete="off"
    @submit.prevent="submit"
  >
    <ElFormItem
      prop="current"
      label="当前密码"
      :rules="{ required: true, message: '请输入当前密码' }"
    >
      <ElInput
        v-model="fields.current"
        type="password"
        :prefix-icon="Lock"
        show-password
        placeholder="请输入当前密码"
        autocomplete="off"
      />
    </ElFormItem>
    <div>
      <ElFormItem prop="next" label="新密码" :rules="{ validator: checkStrength, trigger: 'blur' }">
        <ElInput
          v-model="fields.next"
          type="password"
          :prefix-icon="Lock"
          show-password
          placeholder="请输入新密码"
          autocomplete="new-password"
        />
      </ElFormItem>
      <PasswordStrength :length="Array.from(fields.next).length" :types="types" />
      <p class="hint">至少 8 位，大写字母、小写字母、数字、特殊符号中至少包含三类。</p>
    </div>
    <ElFormItem
      prop="repeat"
      label="确认新密码"
      :rules="{
        validator: () => fields.next === fields.repeat || new Error('两次输入的新密码不一致'),
        trigger: 'blur',
      }"
    >
      <ElInput
        v-model="fields.repeat"
        type="password"
        :prefix-icon="Lock"
        show-password
        placeholder="请再次输入新密码"
        autocomplete="new-password"
      />
    </ElFormItem>
    <AppCallout>修改成功后，所有设备都需重新登录。</AppCallout>
    <p v-if="errorText" role="alert">{{ errorText }}</p>
  </ElForm>
</template>
<style scoped lang="scss">
.hint {
  font-size: 12px;
  color: var(--modal-muted);
  margin-top: 4px;
}
</style>
