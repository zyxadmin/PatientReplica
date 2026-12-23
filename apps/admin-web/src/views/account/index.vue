<script setup lang="ts">
import { ref } from 'vue'
import { useAuthStore } from '@/stores/useAuthStore'
import { authApi, explain } from '@/api/auth'
import { ElButton } from 'element-plus'
import AppDialog from '@/components/common/AppDialog.vue'

import 'element-plus/es/components/form/style/css'
import 'element-plus/es/components/form-item/style/css'
import 'element-plus/es/components/input/style/css'
import CreateAccount from './CreateAccount.vue'
import MyProfile from './MyProfile.vue'
import PasswordForm from './PasswordForm.vue'

defineProps<{ avatar?: string; action: 'profile' | 'create' | 'logout' | 'password' }>()
defineEmits<{ closed: [created?: boolean] }>()
const auth = useAuthStore()
const visible = ref(true)
const busy = ref(false)
const errorText = ref('')
async function logout() {
  if (busy.value) return
  busy.value = true
  try {
    await auth.authorized(authApi.logout)
    auth.reset('已退出登录')
  } catch (error) {
    errorText.value = '退出失败，' + explain(error)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <CreateAccount v-if="action === 'create'" @closed="$emit('closed', $event)" />
  <AppDialog
    v-else
    v-model="visible"
    :title="action === 'profile' ? '个人资料' : action === 'password' ? '修改密码' : '退出登录'"
    :width="action === 'password' ? 460 : 400"
    :locked="busy"
    @closed="$emit('closed')"
  >
    <template v-if="action === 'password'" #identity>
      <span class="person" :title="auth.user?.real_name + ' · ' + auth.user?.username">
        <img v-if="avatar" :src="avatar" alt="" /><span>{{ auth.user?.real_name }}</span> ·
        <code>{{ auth.user?.username }}</code>
      </span>
    </template>
    <MyProfile v-if="action === 'profile'" />
    <PasswordForm v-else-if="action === 'password'" v-model:busy="busy" />
    <template v-else>
      <p class="question">确定退出当前账号 {{ auth.user?.username }} 吗？</p>
      <p>仅退出当前浏览器，其他设备不受影响。</p>
      <p v-if="errorText" role="alert">{{ errorText }}</p>
    </template>
    <template #footer>
      <ElButton :disabled="busy" @click="visible = false">{{
        action === 'profile' ? '关闭' : '取消'
      }}</ElButton>
      <ElButton
        v-if="action === 'password'"
        type="primary"
        form="change-password"
        native-type="submit"
        :loading="busy"
        :disabled="busy"
        >确认修改</ElButton
      >
      <ElButton
        v-else-if="action === 'logout'"
        type="primary"
        :loading="busy"
        :disabled="busy"
        @click="logout"
        >退出登录</ElButton
      >
    </template>
  </AppDialog>
</template>
<style scoped lang="scss">
.person {
  display: flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  height: 28px;
  padding: 0 10px;
  background: var(--bg-row-hover);
  border: 1px solid var(--modal-line);
  border-radius: 6px;
  font-size: 12px;
  img {
    width: 18px;
    height: 18px;
    border-radius: 50%;
    object-fit: cover;
  }
  span,
  code {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    font-size: inherit;
  }
}
.question {
  font-weight: 600;
  margin-bottom: 8px;
  color: var(--text-primary);
}
[role='alert'] {
  margin-top: 10px;
}
</style>
