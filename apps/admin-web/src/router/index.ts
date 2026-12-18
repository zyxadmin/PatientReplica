import { institutionsPath, odsPath, upcomingRoutes } from './sections'
import { useAuthStore } from '@/stores/useAuthStore'
import { createRouter, createWebHistory } from 'vue-router'

const router = createRouter({
  history: createWebHistory(),
  routes: [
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
      meta: { title: '操作日志' },
    },
    {
      path: '/admin-users',
      name: 'admin-users',
      component: () => import('@/views/admin-users/index.vue'),
      meta: { title: '管理员管理' },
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
    ...upcomingRoutes,
    {
      path: '/:pathMatch(.*)*',
      name: 'not-found',
      component: () => import('@/views/NotFound.vue'),
      meta: { title: '页面不存在' },
    },
  ],
})
router.beforeEach(async (to) => {
  const auth = useAuthStore()
  await auth.restore()
  if (to.name === 'home') return { name: auth.user ? 'operation-logs' : 'login' }
  if (to.name === 'login' && auth.user) return { name: 'operation-logs' }
  if (!auth.user && !['login', 'health', 'not-found'].includes(String(to.name)))
    return { name: 'login' }
})
router.afterEach((to, _from, failure) => {
  if (!failure) document.title = String(to.meta.title) + ' · PatientReplica'
})
export default router
