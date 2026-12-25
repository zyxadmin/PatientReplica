import AccessState from '@/views/AccessState.vue'
import { canVisit } from './access'
import {
  systemGroup,
  institutionsPath,
  odsPath,
  upcomingRoutes,
  basesPath,
  literaturePath,
  sourcesPath,
} from './sections'
import { useAuthStore } from '@/stores/useAuthStore'
import { createRouter, createWebHistory } from 'vue-router'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/access',
      name: 'access',
      component: AccessState,
      meta: { title: '访问权限' },
    },
    { path: '/', name: 'home', component: () => import('@/views/health/index.vue') },
    {
      path: '/login',
      name: 'login',
      component: () => import('@/views/login/index.vue'),
      meta: { title: '登录', standalone: true },
    },
    {
      path: '/health',
      name: 'health',
      component: () => import('@/views/health/index.vue'),
      meta: { title: '系统状态' },
    },
    {
      path: '/operation-logs',
      name: 'operation-logs',
      component: () => import('@/views/operation-logs/index.vue'),
      meta: { title: '操作日志', section: systemGroup.title },
    },
    {
      path: '/admin-users',
      name: 'admin-users',
      component: () => import('@/views/admin-users/index.vue'),
      meta: { title: '管理员管理', section: systemGroup.title },
    },
    {
      path: '/departments',
      name: 'departments',
      component: () => import('@/views/directory/index.vue'),
      props: { kind: 'departments' },
      meta: { title: '部门管理', section: systemGroup.title },
    },
    {
      path: '/roles',
      name: 'roles',
      component: () => import('@/views/directory/index.vue'),
      props: { kind: 'roles' },
      meta: { title: '角色管理', section: systemGroup.title },
    },
    {
      path: institutionsPath,
      name: 'medical-institutions',
      component: () => import('@/views/medical-institutions/index.vue'),
      meta: { title: '医疗机构', section: '数据中心' },
    },
    {
      path: odsPath,
      name: 'ods',
      component: () => import('@/views/ods/index.vue'),
      meta: { title: '原始数据管理', section: '数据中心' },
    },
    {
      path: literaturePath,
      name: 'literature',
      component: () => import('@/views/literature/index.vue'),
      meta: { title: '文献检索', section: '知识库管理' },
    },
    {
      path: sourcesPath,
      name: 'literature-sources',
      component: () => import('@/views/literature-sources/index.vue'),
      meta: { title: '数据源管理', section: '知识库管理' },
    },
    ...['/knowledge/documents', '/knowledge/retrieval'].map((path) => ({
      path,
      component: AccessState,
      meta: { knowledgeBookmark: true },
    })),
    ...upcomingRoutes,
    {
      path: '/:pathMatch(.*)*',
      name: 'not-found',
      component: () => import('@/views/NotFound.vue'),
      meta: { title: '页面不存在' },
    },
  ],
})
// 守卫读回新权限时，旧页可能尚未卸载。旧页不得在此期间另起导航。
export let checkingNavigation = false
router.beforeEach(async (to, from) => {
  const auth = useAuthStore()
  await auth.restore()
  const publicRoute = ['health', 'not-found', 'login'].includes(String(to.name))
  if (!auth.user) return publicRoute || { name: 'login' }
  // 同一次守卫重定向复用刚取得的权限，业务内翻页与筛选不重新鉴权。
  if (
    !to.redirectedFrom &&
    (!auth.grants || (!publicRoute && to.path !== from.path) || to.name === 'login')
  ) {
    checkingNavigation = true
    try {
      await auth.refreshPermissions()
    } finally {
      checkingNavigation = false
    }
  }
  if (!auth.user) return to.name === 'login' || { name: 'login' }
  if (to.name === 'health' || to.name === 'not-found') return true
  // 旧书签必须先走本次权限刷新，不能在静态 redirect 中读取上次登录的权限。
  if (to.meta.knowledgeBookmark) {
    if (auth.isAdmin) return basesPath
    if (auth.canSearchLiterature) return literaturePath
    if (auth.canViewSources) return sourcesPath
    return { name: auth.landing }
  }
  if (to.name === 'access' && auth.landing === 'access') return true
  if (to.name === 'home' || to.name === 'login' || to.name === 'access' || !canVisit(to, auth))
    return { name: auth.landing }
})
router.afterEach((to, _from, failure) => {
  if (!failure) document.title = String(to.meta.title) + ' · PatientReplica'
})
export default router
