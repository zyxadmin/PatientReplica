<script setup lang="ts">
import { onMounted, shallowRef } from 'vue'
import { ElButton } from 'element-plus'
import { authApi } from '@/api/auth'
import { useAuthStore } from '@/stores/useAuthStore'
import { useAdminRead } from '@/composables/useAdminRead'
const auth = useAuthStore()
const profile = shallowRef<Awaited<ReturnType<typeof authApi.profile>>>()
const { run, error, loading } = useAdminRead('未找到本人资料')
function load() {
  void run(authApi.profile, (data) => {
    if (data.id !== auth.user?.id) {
      auth.expire()
      return
    }
    profile.value = data
  })
}
onMounted(load)
</script>
<template>
  <p v-if="loading" role="status">正在加载个人资料…</p>
  <p v-else-if="error" role="alert">{{ error }} <ElButton @click="load">重试</ElButton></p>
  <dl v-else-if="profile">
    <dt>姓名</dt>
    <dd>{{ profile.real_name }}</dd>
    <dt>用户名</dt>
    <dd>{{ profile.username }}</dd>
    <dt>手机号</dt>
    <dd>{{ profile.phone }}</dd>
    <dt>邮箱</dt>
    <dd>{{ profile.email || '—' }}</dd>
    <dt>密码更新时间</dt>
    <dd>{{ new Date(profile.password_updated_at).toLocaleString('zh-CN', { hour12: false }) }}</dd>
  </dl>
</template>
<style scoped lang="scss">
dl {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 14px 18px;
  margin: 0;
}
dt {
  color: var(--text-secondary);
}
dd {
  margin: 0;
  overflow-wrap: anywhere;
}
</style>
