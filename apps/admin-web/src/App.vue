<script setup lang="ts">
import { watch, onBeforeUnmount } from 'vue'
import { useRouter, type RouteLocationNormalized } from 'vue-router'
import { useAuthStore } from '@/stores/useAuthStore'
import { canVisit } from '@/router/access'
import AccessState from '@/views/AccessState.vue'
import AdminLayout from '@/layouts/AdminLayout.vue'
const auth = useAuthStore()
const router = useRouter()
function pageKey(name: RouteLocationNormalized['name']) {
  // 入口权限由 canVisit 控制。编辑页只随本页有效权限变化重建，保留无关权限刷新时的草稿。
  if (name === 'medical-institutions')
    return [
      name,
      auth.canReadInstitutions,
      auth.canCreateInstitutions,
      auth.canUpdateInstitutions,
      auth.canChangeInstitutionStatus,
    ].join('|')
  if (name === 'literature') return 'literature|' + auth.canManageDiseases
  if (name === 'literature-sources')
    return [
      'literature-sources',
      auth.canEditSources,
      auth.canTestSources,
      auth.canChangeSourceStatus,
    ].join('|')
  // ODS 写权限由操作区处理，避免自动重查原始记录。
  if (name === 'ods') return Number(auth.canReadRecords)
  return auth.isAdmin ? 'admin' : auth.grants?.permissions.join('|')
}
watch(
  () => auth.notice,
  (notice) => {
    if (notice) void router.replace({ name: 'login' })
  },
)
const stopSessionObserver = auth.observeSession()
function visibility() {
  if (globalThis.document.hidden) auth.checkTime()
  else void auth.verifySession()
}
function resume(event: globalThis.PageTransitionEvent) {
  if (event.persisted) void auth.verifySession()
}
globalThis.document.addEventListener('visibilitychange', visibility)
globalThis.addEventListener('pageshow', resume)
onBeforeUnmount(() => {
  stopSessionObserver()
  globalThis.document.removeEventListener('visibilitychange', visibility)
  globalThis.removeEventListener('pageshow', resume)
})
</script>
<template>
  <RouterView v-if="$route.meta.standalone" />
  <AdminLayout v-else-if="$route.matched.length">
    <RouterView v-if="canVisit($route, auth)" :key="pageKey($route.name)" />
    <AccessState v-else-if="auth.user" />
  </AdminLayout>
</template>
