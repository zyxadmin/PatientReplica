<script setup lang="ts">
import { watch, onBeforeUnmount } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/useAuthStore'
import { canVisit } from '@/router/access'
import AccessState from '@/views/AccessState.vue'
import AdminLayout from '@/layouts/AdminLayout.vue'
const auth = useAuthStore()
const router = useRouter()
watch(
  () => auth.notice,
  (notice) => {
    if (notice) void router.replace({ name: 'login' })
  },
)
globalThis.document.addEventListener('visibilitychange', auth.checkTime)
onBeforeUnmount(() => globalThis.document.removeEventListener('visibilitychange', auth.checkTime))
</script>
<template>
  <RouterView v-if="$route.meta.standalone" />
  <AdminLayout v-else-if="$route.matched.length">
    <!-- ODS 只在读取范围变化时重建，写权限变化由操作区处理，避免自动重查原始记录。 -->
    <RouterView
      v-if="canVisit($route, auth)"
      :key="
        $route.name === 'ods'
          ? Number(auth.canReadRecords)
          : auth.isAdmin
            ? 'admin'
            : auth.grants?.permissions.join('|')
      "
    />
    <AccessState v-else-if="auth.user" />
  </AdminLayout>
</template>
