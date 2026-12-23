<script setup lang="ts">
import { ref } from 'vue'
import { ElButton, ElIcon } from 'element-plus'
import { Lock, Warning } from '@element-plus/icons-vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/useAuthStore'
const auth = useAuthStore()
const router = useRouter()
const busy = ref(false)
async function retry() {
  if (busy.value) return
  busy.value = true
  try {
    await router.replace({ name: 'home' })
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <section class="panel access-state" aria-live="polite">
    <ElIcon :size="32" aria-hidden="true"
      ><Warning v-if="auth.accessFailed" /><Lock v-else
    /></ElIcon>
    <h1>
      {{
        auth.accessFailed
          ? '权限加载失败'
          : auth.landing === 'access'
            ? '暂无访问权限'
            : '无权访问当前页面'
      }}
    </h1>
    <p>
      {{
        auth.accessFailed
          ? '暂时无法获取你的访问权限，请稍后重试。'
          : auth.landing === 'access'
            ? '如需使用业务模块，请联系管理员授权。你仍可通过用户菜单查看个人资料、修改密码或退出登录。'
            : '你的权限已变更，请返回可访问的模块。'
      }}
    </p>
    <ElButton type="primary" :loading="busy" @click="retry">{{
      auth.accessFailed ? '重试' : auth.landing === 'access' ? '刷新权限' : '返回首页'
    }}</ElButton>
  </section>
</template>
<style scoped lang="scss">
.access-state {
  text-align: center;
  padding: clamp(32px, 8vh, 88px) var(--card-padding);
  .el-icon {
    color: var(--color-primary);
  }
  h1 {
    font-size: 20px;
    margin: 16px 0 8px;
  }
  p {
    max-width: 32em;
    line-height: 1.7;
    margin: 0 auto 20px;
    color: var(--text-secondary);
  }
}
</style>
