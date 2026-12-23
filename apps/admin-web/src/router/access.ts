import type { RouteLocationNormalized } from 'vue-router'
import type { useAuthStore } from '@/stores/useAuthStore'

export function canVisit(route: RouteLocationNormalized, auth: ReturnType<typeof useAuthStore>) {
  if (route.name === 'health' || route.name === 'not-found') return true
  if (!auth.user) return false
  if (route.name === 'access') return true
  return route.name === 'medical-institutions'
    ? auth.canVisitInstitutions
    : route.name === 'ods'
      ? auth.canViewOds
      : auth.isAdmin
}
