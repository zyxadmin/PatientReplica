import { createPinia } from 'pinia'
import { expect, it, vi } from 'vitest'
import router from '@/router'
import { useAuthStore } from '@/stores/useAuthStore'

// 仅替换浏览器历史栈，保留应用实际注册的路由（含 upcomingRoutes）。
vi.mock('vue-router', async (original) => {
  const vueRouter = await original<typeof import('vue-router')>()
  return { ...vueRouter, createWebHistory: vueRouter.createMemoryHistory }
})

const sources = '/knowledge/sources'

it('业务页和两个占位各注册一次，两个旧书签不再生成占位页', () => {
  const routes = router.getRoutes()
  for (const [path, title] of [
    [sources, '数据源管理'],
    ['/knowledge/bases', '医疗资料库'],
    ['/knowledge/tasks', '采集任务'],
  ] as const) {
    const records = routes.filter((route) => route.path === path)
    expect.soft(records, path).toHaveLength(1)
    expect.soft(router.resolve(path).meta).toMatchObject({ title, section: '知识库管理' })
  }
  for (const path of ['/knowledge/documents', '/knowledge/retrieval']) {
    expect
      .soft(
        routes.filter((route) => route.path === path),
        path,
      )
      .toHaveLength(1)
    expect.soft(String(router.resolve(path).meta.title)).not.toMatch(/文档入库与切片|召回测试/)
  }
})

it('文献检索唯一注册在知识库管理，不能落到占位、旧书签或兜底路由', () => {
  const path = '/knowledge/literature'
  const matches = router
    .getRoutes()
    .filter((route) => route.path === path || route.meta.title === '文献检索')
  expect(matches).toHaveLength(1)
  const resolved = router.resolve(path)
  expect(resolved.meta).toMatchObject({ title: '文献检索', section: '知识库管理' })
  const record = resolved.matched.at(-1)
  expect(record).toBe(matches[0])
  expect(record?.redirect).toBeUndefined()
  expect(record?.components?.default).toBeDefined()
  expect(record?.components?.default).not.toBe(
    router.resolve('/knowledge/tasks').matched.at(-1)?.components?.default,
  )
})

it('只读身份不能写配置、换址、切换状态或发起连接测试', () => {
  const auth = useAuthStore(createPinia())
  auth.accept({
    id: '81',
    username: 'reader',
    real_name: '测试员',
    csrf_token: 'fixture-only',
    expires_at: new Date(Date.now() + 3600000).toISOString(),
  })
  try {
    auth.grants = { is_admin: false, permissions: ['literature_sources.view'] }
    // 仅检查拟定的前端操作能力，缺失不能算明确拒绝，不输出会话。
    for (const action of [
      'canEditSources',
      'canChangeSourceApi',
      'canChangeSourceStatus',
      'canTestSources',
    ]) {
      expect.soft(Reflect.get(auth, action), action).toBe(false)
    }
  } finally {
    auth.reset()
  }
})
