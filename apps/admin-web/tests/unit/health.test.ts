import axios, { AxiosError, type AxiosAdapter } from 'axios'
import { afterAll, expect, it, vi } from 'vitest'

const original = axios.defaults.adapter
const adapter = vi.fn<AxiosAdapter>()
axios.defaults.adapter = adapter
const { getLiveness, getReadiness } = await import('@/api/health')
afterAll(() => {
  axios.defaults.adapter = original
})

const success = { code: 'SUCCESS', message: 'ok', data: { status: 'ok' }, request_id: 'req_1' }
function respond(data: unknown, status = 200) {
  adapter.mockImplementationOnce(async (config) => {
    const response = { data, status, statusText: '', headers: { 'x-request-id': 'req_1' }, config }
    if (status >= 400) throw new AxiosError('internal', undefined, config, undefined, response)
    return response
  })
}

it('returns the entire envelope and sends the contract path with a timeout', async () => {
  respond(success)
  await expect(getLiveness()).resolves.toEqual(success)
  expect(adapter).toHaveBeenLastCalledWith(
    expect.objectContaining({ method: 'get', url: '/api/v1/health/live', timeout: 10000 }),
  )
})

it.each([
  null,
  '<html>',
  { ...success, request_id: 'other' },
  success,
  { ...success, data: { status: 'ready' } },
  { ...success, code: 'FAIL', data: { status: 'ready', database: 'ok' } },
])('rejects malformed ready response %#', async (body) => {
  respond(body)
  await expect(getReadiness()).rejects.toMatchObject({ code: 'INVALID_RESPONSE', status: 200 })
})

it('preserves status, trace and business code without exposing backend details', async () => {
  respond(
    { code: 'DATABASE_UNAVAILABLE', message: 'private', data: null, request_id: 'req_1' },
    503,
  )
  await expect(getReadiness()).rejects.toMatchObject({
    status: 503,
    code: 'DATABASE_UNAVAILABLE',
    requestId: 'req_1',
    message: '服务请求失败，请重试',
  })
})

it.each([
  [401, '请重新登录'],
  [403, '没有访问权限'],
  [502, '服务请求失败，请重试'],
] as const)('handles a non-JSON HTTP %i', async (status, message) => {
  respond('<html>private</html>', status)
  await expect(getLiveness()).rejects.toMatchObject({
    code: 'HTTP_ERROR',
    status,
    requestId: 'req_1',
    message,
  })
})

it('distinguishes timeout and cancellation', async () => {
  adapter.mockRejectedValueOnce(new AxiosError('timeout', 'ECONNABORTED'))
  await expect(getReadiness()).rejects.toMatchObject({ code: 'TIMEOUT' })
  await expect(getLiveness(AbortSignal.abort())).rejects.toMatchObject({ code: 'CANCELED' })
})
