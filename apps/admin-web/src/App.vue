<script setup lang="ts">
import { watch, onBeforeUnmount } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/useAuthStore'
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
  <AdminLayout v-else-if="$route.matched.length"><RouterView /></AdminLayout>
</template>
