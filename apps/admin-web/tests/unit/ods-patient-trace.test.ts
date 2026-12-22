import { createPinia } from 'pinia'
import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { expect, it, onTestFinished } from 'vitest'
import { useAuthStore } from '@/stores/useAuthStore'
import { useRead } from '@/views/ods/read'
import { fileDetail } from '@/api/ods/validate'
import { mockRead } from '@/api/ods/sample'

const ordinary = mockRead(new URL('http://127.0.0.1:5178/api/v1/ods/files/31'))
const sheet = {
  sheet_id: '41',
  sheet_no: 2,
  sheet_name: '记录明细',
  data_domain: '来源记录明细',
  queryable: true,
  matched_count: 1,
  reason: null,
  first_cursor: 'cursor_A',
}
const domain = { data_domain: '来源记录明细', matched_count: 1, complete: true }
const trace = { complete: true, matched_total: 1, warnings: [], sheets: [sheet], domains: [domain] }

it('普通详情和作废响应兼容缺省或空追溯对象，允许正式统计结构', () => {
  expect(fileDetail(ordinary)).toBe(true)
  expect(
    fileDetail({
      ...ordinary,
      voided_at: '2026-12-22T01:00:00Z',
      voided_by: '管理员',
      void_reason: '历史',
      patient_trace: null,
    }),
  ).toBe(true)
  expect(fileDetail({ ...ordinary, patient_trace: trace })).toBe(true)
})

it('FileDetail 拒绝错误的追溯字段类型，保留 null 与 0、字符串 ID 的区别', () => {
  const invalid = [
    false,
    {},
    { ...trace, complete: 0 },
    { ...trace, matched_total: -1 },
    { ...trace, warnings: [1] },
    { ...trace, domains: [{ ...domain, complete: 'false' }] },
    { ...trace, domains: [{ ...domain, matched_count: 1.1 }] },
    ...[
      { sheet_id: 41 },
      { sheet_no: 0 },
      { queryable: 'true' },
      { matched_count: '0' },
      { reason: [] },
      { first_cursor: 5 },
    ].map((delta) => ({ ...trace, sheets: [{ ...sheet, ...delta }] })),
  ]
  for (const [i, patient_trace] of invalid.entries())
    expect.soft(fileDetail({ ...ordinary, patient_trace }), '无效结构 ' + i).toBe(false)
})

// 在组件上下文中验证现有读取机制，字符串仅用于区分请求。
async function setupRead() {
  const pinia = createPinia()
  const auth = useAuthStore(pinia)
  auth.accept({
    id: '1',
    real_name: '测试管理员',
    username: 'test_admin',
    csrf_token: 'test-only',
    expires_at: new Date(Date.now() + 3600000).toISOString(),
  })
  onTestFinished(() => auth.reset())
  let read!: ReturnType<typeof useRead<string>>
  const app = createSSRApp({
    setup() {
      read = useRead<string>()
      return () => null
    },
  })
  await renderToString(app.use(pinia))
  return { read, auth }
}

function pendingRead(read: ReturnType<typeof useRead<string>>) {
  let signal!: AbortSignal
  let resolve!: (value: string) => void
  let reject!: (error: Error) => void
  const done = read.run((s) => {
    signal = s
    // 即使请求已被取消，仍允许主动交付迟到结果，检验写回保护。
    return new Promise<string>((ok, fail) => {
      resolve = ok
      reject = fail
    })
  })
  return { signal, resolve, reject, done }
}

it('切换患者后，旧请求的失败不能提前结束新查询，旧成功也不能覆盖新结果', async () => {
  const { read } = await setupRead()
  const first = pendingRead(read)
  const second = pendingRead(read)
  const latest = pendingRead(read)
  expect(first.signal.aborted).toBe(true)
  expect(second.signal.aborted).toBe(true)
  second.reject(new Error('过期请求'))
  expect(await second.done).toBeUndefined()
  expect(read.loading.value).toBe(true)
  expect(read.error.value).toBe('')
  latest.resolve('SIM-P00001')
  expect(await latest.done).toBe('SIM-P00001')
  first.resolve('SIM-P00119')
  expect(await first.done).toBeUndefined()
  expect(read.data.value).toBe('SIM-P00001')
  expect(read.loading.value).toBe(false)
})

it('重查立即清空前一患者结果，重置后在途请求不能恢复数据', async () => {
  const { read } = await setupRead()
  await read.run(async () => 'SIM-P00119')
  expect(read.data.value).toBe('SIM-P00119')
  const next = pendingRead(read)
  expect(read.data.value).toBeUndefined()
  read.clear()
  expect(next.signal.aborted).toBe(true)
  next.resolve('SIM-P00001')
  expect(await next.done).toBeUndefined()
  expect(read.data.value).toBeUndefined()
  expect(read.error.value).toBe('')
  expect(read.loading.value).toBe(false)
})

it('会话结束会中止查询，旧会话的迟到结果不可显示', async () => {
  const { read, auth } = await setupRead()
  const pending = pendingRead(read)
  auth.reset()
  expect(pending.signal.aborted).toBe(true)
  pending.resolve('SIM-P00119')
  expect(await pending.done).toBeUndefined()
  expect(read.data.value).toBeUndefined()
  expect(read.loading.value).toBe(false)
})
