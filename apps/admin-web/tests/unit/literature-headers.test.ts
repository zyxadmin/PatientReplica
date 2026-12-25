import axios, { type AxiosAdapter } from 'axios'
import { afterEach, expect, it, vi } from 'vitest'
import type { operations } from '@/types/generated/openapi'

type Headers = NonNullable<operations['list_literature_results']['parameters']['header']>
const count = '/api/v1/literature-counts?source_id=2&source_version=7'
const list = count.replace('-counts', '-results')
const terms = Buffer.from(JSON.stringify({ temporary_terms: ['公开示例'] })).toString('base64url')
const words: Headers = { 'X-Literature-Terms': terms }
const both: Headers = { ...words, 'X-Literature-Cursor': 'opaque-fixture' }
const original = axios.defaults.adapter
const adapter = vi.fn<AxiosAdapter>(async (config) => ({
  data: { request_id: 'fixture' },
  status: 200,
  statusText: 'OK',
  headers: {},
  config,
}))

afterEach(() => {
  axios.defaults.adapter = original
  adapter.mockClear()
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  vi.resetModules()
})

async function setup(base = '/') {
  vi.stubGlobal('location', new URL('http://127.0.0.1:5178/knowledge/literature'))
  vi.stubEnv('VITE_API_BASE_URL', base)
  axios.defaults.adapter = adapter
  const { request } = await import('@/utils/request')
  // literature 是待审的前端局部选项名，私密头名直接取自生成契约。
  return (path: string, literature?: Headers, method: 'get' | 'post' = 'get', ods = false) => {
    const options = {
      path,
      method,
      literature,
      ...(ods ? { odsPatient: { 'X-ODS-Patient-No': 'example' } } : {}),
    }
    return request.json(options, 200, (value): value is { request_id: string } => !!value)
  }
}

it('计数和列表只转交各自的头，后续普通请求无残留', async () => {
  const send = await setup()
  await send(count, words)
  await send(list, both)
  await send('/api/v1/literature-options')
  expect(adapter).toHaveBeenCalledTimes(3)
  for (const [index, expected] of [words, both, {}].entries()) {
    const headers = adapter.mock.calls[index]![0].headers
    for (const name of ['X-Literature-Terms', 'X-Literature-Cursor'] as const) {
      expect.soft(headers.get(name) === (expected as Headers)[name], name).toBe(true)
    }
  }
})

const invalid: [string, string, Headers, ('get' | 'post')?, boolean?][] = [
  ['计数夹带分页', count, both],
  ['非 GET', list, both, 'post'],
  ['跨源绝对地址', 'https://outside.invalid' + list, both],
  ['协议相对地址', '//outside.invalid' + list, both],
  ['跨源基础地址', list, both],
  ['前缀碰撞', list.replace('results', 'results-extra'), both],
  ['目录穿越', list.replace('results', 'results/../health'), both],
  ['病种维护', '/api/v1/literature-diseases', words],
  ['其他业务头', '/api/v1/ods/files/1', both, 'get', true],
  ['词头超限', list, { 'X-Literature-Terms': 'a'.repeat(3073) }],
  ['分页超限', list, { 'X-Literature-Cursor': 'b'.repeat(4097) }],
]
it.each(invalid)('私密头在进入适配器之前拒绝%s', async (label, path, headers, method, ods) => {
  const send = await setup(label === '跨源基础地址' ? 'https://outside.invalid/' : '/')
  const result = await send(path, headers, method, ods).then(
    () => false,
    () => true,
  )
  expect.soft(adapter.mock.calls.length).toBe(0)
  expect(result).toBe(true)
})
