import axios from 'axios'
import type { operations } from '@/types/generated/openapi'

const client = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || '/',
  timeout: 10000,
  allowAbsoluteUrls: false,
})

export class RequestError extends Error {
  constructor(
    message: string,
    readonly code: string,
    readonly status?: number,
    readonly requestId?: string,
    readonly retryAfter?: number,
  ) {
    super(message)
    this.name = 'RequestError'
  }
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function traceId(value: unknown): string | undefined {
  return typeof value === 'string' && /^[\w.-]{1,128}$/.test(value) ? value : undefined
}

function normalizeFailure(error: unknown): RequestError {
  if (axios.isCancel(error)) return new RequestError('请求已取消', 'CANCELED')
  if (!axios.isAxiosError<unknown>(error))
    return new RequestError('请求失败，请重试', 'REQUEST_FAILED')
  if (error.code === 'ECONNABORTED' || error.code === 'ETIMEDOUT')
    return new RequestError('请求超时，请重试', 'TIMEOUT')
  if (!error.response) return new RequestError('连接失败，请检查网络或服务地址', 'NETWORK_ERROR')
  const { data, status, headers } = error.response
  const body = isRecord(data) ? data : undefined
  const requestId = traceId(body?.request_id) ?? traceId(headers['x-request-id'])
  const code =
    typeof body?.code === 'string' && /^[A-Z][A-Z0-9_]{0,79}$/.test(body.code)
      ? body.code
      : 'HTTP_ERROR'
  const message =
    status === 403 && code === 'AUTH_ORIGIN_FORBIDDEN'
      ? '请求来源不受信任，请从管理后台打开页面'
      : status === 403 && code === 'AUTH_CSRF_INVALID'
        ? '请求安全校验失败，请刷新页面后重试'
        : status === 401
          ? '请重新登录'
          : status === 403
            ? '没有访问权限'
            : '服务请求失败，请重试'
  const seconds = Number(headers['retry-after'])
  return new RequestError(
    message,
    code,
    status,
    requestId,
    status === 429 && Number.isSafeInteger(seconds) && seconds > 0 ? seconds : undefined,
  )
}

interface Options {
  method: 'get' | 'post' | 'patch' | 'put' | 'delete'
  path: string
  signal?: AbortSignal
  timeout?: number
  csrf?: string
  idempotencyKey?: string
  literature?: NonNullable<operations['list_literature_results']['parameters']['header']>
  odsPatient?: { 'X-ODS-Patient-No': string; 'X-ODS-File-Id'?: string }
  mapFailure?: (error: RequestError, body: unknown) => RequestError
  body?: unknown
}
function privateHeaders(options: Options) {
  if (!options.literature) return {}
  const terms = options.literature['X-Literature-Terms']
  const cursor = options.literature['X-Literature-Cursor']
  const route = options.path.split('?')[0]
  const list = route === '/api/v1/literature-results'
  const invalid = () => new RequestError('检索条件或分页凭据无效', 'INVALID_QUERY')
  if (
    options.method !== 'get' ||
    options.odsPatient ||
    options.body ||
    options.csrf ||
    options.idempotencyKey ||
    (!list && route !== '/api/v1/literature-counts') ||
    (terms !== undefined && !/^[a-zA-Z0-9_-]{1,3072}$/.test(terms)) ||
    (cursor !== undefined && (!list || cursor.length > 4096 || !/^[a-zA-Z0-9_-]+=*$/.test(cursor)))
  )
    throw invalid()
  const target = new URL(client.getUri({ url: options.path }), location.origin)
  if (
    target.origin !== location.origin ||
    target.pathname !== route ||
    target.hash ||
    target.username ||
    target.password
  )
    throw invalid()
  return {
    ...(terms ? { 'X-Literature-Terms': terms } : {}),
    ...(cursor ? { 'X-Literature-Cursor': cursor } : {}),
  }
}
async function send(options: Options) {
  const { method, path, body, signal, csrf } = options
  const patient = options.odsPatient
  if (patient) {
    const detail = patient['X-ODS-File-Id'] !== undefined
    const allowed = detail
      ? /^\/api\/v1\/ods\/sheets\/[1-9]\d*\/records\?/.test(path)
      : /^\/api\/v1\/ods\/files\/[1-9]\d*$/.test(path)
    if (method !== 'get' || !allowed || !patient['X-ODS-Patient-No'])
      throw new RequestError('查询条件无效', 'INVALID_QUERY')
  }
  return client
    .request<unknown>({
      url: path,
      timeout: options.timeout,
      method,
      signal,
      data: body,
      headers: {
        ...privateHeaders(options),
        ...(patient ? { 'X-ODS-Patient-No': patient['X-ODS-Patient-No'] } : {}),
        ...(patient?.['X-ODS-File-Id'] ? { 'X-ODS-File-Id': patient['X-ODS-File-Id'] } : {}),
        ...(csrf ? { 'X-CSRF-Token': csrf } : {}),
        ...(options.idempotencyKey ? { 'Idempotency-Key': options.idempotencyKey } : {}),
      },
    })
    .catch((error: unknown) => {
      const failure = normalizeFailure(error)
      if (options.mapFailure && axios.isAxiosError<unknown>(error) && error.response) {
        const id = traceId(error.response.headers['x-request-id'])
        if (!id || id === failure.requestId) throw options.mapFailure(failure, error.response.data)
      }
      throw failure
    })
}

function invalid(status: number, id?: string) {
  return new RequestError('服务响应异常，请重试', 'INVALID_RESPONSE', status, id)
}
async function json<T>(
  options: Options,
  statusCode: 200 | 201 | 202,
  validate: (body: unknown) => body is T,
): Promise<T> {
  const { data, status, headers } = await send(options)
  const id = traceId(headers['x-request-id'])
  if (
    status !== statusCode ||
    !isRecord(data) ||
    !traceId(data.request_id) ||
    (id && id !== data.request_id) ||
    !validate(data)
  )
    throw invalid(status, id)
  return data
}
export const request = {
  get<T>(path: string, validate: (body: unknown) => body is T, signal?: AbortSignal) {
    return json({ method: 'get', path, signal }, 200, validate)
  },
  json,
  async empty(options: Options) {
    const { status, headers } = await send(options)
    if (status !== 204) throw invalid(status, traceId(headers['x-request-id']))
  },
}
