import type { components, paths } from '@/types/generated/openapi'
import { isRecord, request, RequestError } from '@/utils/request'
type Schema = components['schemas']
export type Identity = Schema['Identity']
export type Captcha = Schema['CaptchaImage']
type Envelope<T> = { code: 'SUCCESS'; message: string; request_id: string; data: T }

function nonempty(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0
}
function identity(value: unknown): value is Identity {
  return (
    isRecord(value) &&
    nonempty(value.id) &&
    nonempty(value.real_name) &&
    nonempty(value.username) &&
    nonempty(value.csrf_token) &&
    nonempty(value.expires_at) &&
    Number.isFinite(Date.parse(value.expires_at))
  )
}
function picture(value: unknown): value is Captcha {
  return (
    isRecord(value) &&
    nonempty(value.captcha_id) &&
    nonempty(value.image_base64) &&
    value.image_base64.startsWith('iVBOR') &&
    typeof value.expires_in === 'number' &&
    Number.isSafeInteger(value.expires_in) &&
    value.expires_in > 0
  )
}
function created(value: unknown): value is Schema['CreatedUser'] {
  return (
    isRecord(value) &&
    nonempty(value.id) &&
    nonempty(value.username) &&
    nonempty(value.initial_password) &&
    value.initial_password.length === 20
  )
}
async function read<T>(
  path: keyof paths,
  method: 'get' | 'post',
  status: 200 | 201,
  check: (v: unknown) => v is T,
  signal: AbortSignal,
  csrf?: string,
  body?: unknown,
) {
  const response = await request.json(
    { path, method, body, csrf, signal },
    status,
    (v): v is Envelope<T> =>
      isRecord(v) && v.code === 'SUCCESS' && typeof v.message === 'string' && check(v.data),
  )
  return response.data
}

export const authApi = {
  current: (signal: AbortSignal) => read('/api/v1/sessions/current', 'get', 200, identity, signal),
  loginImage: (signal: AbortSignal) => read('/api/v1/login-captchas', 'post', 201, picture, signal),
  login: (body: Schema['Login'], signal: AbortSignal) =>
    read('/api/v1/sessions', 'post', 200, identity, signal, undefined, body),
  signupImage: (csrf: string, signal: AbortSignal) =>
    read('/api/v1/registration-captchas', 'post', 201, picture, signal, csrf),
  create: (body: Schema['Registration'], csrf: string, signal: AbortSignal) =>
    read('/api/v1/admin-users', 'post', 201, created, signal, csrf, body),
  logout: (csrf: string, signal: AbortSignal) =>
    request.empty({ path: '/api/v1/sessions/current', method: 'delete', csrf, signal }),
  change: (body: Schema['PasswordChange'], csrf: string, signal: AbortSignal) =>
    request.empty({ path: '/api/v1/admin-users/me/password', method: 'patch', body, csrf, signal }),
}

const messages: Record<string, string> = {
  AUTH_INVALID_CREDENTIALS: '用户名或密码错误',
  AUTH_FORBIDDEN: '请求校验失败，请刷新页面后重试',
  CURRENT_PASSWORD_INVALID: '当前密码错误',
  PASSWORD_UNCHANGED: '新密码不能与当前密码相同',
  CAPTCHA_INVALID: '验证码有误或已失效，请输入新图中的字符',
  COMMON_VALIDATION_ERROR: '请检查填写内容的格式和长度',
  AUTH_DEPENDENCY_UNAVAILABLE: '服务暂不可用，请稍后再试',
}
export function explain(error: unknown, write?: '开户' | '改密') {
  if (!(error instanceof RequestError)) return '请求失败'
  if (
    write &&
    (!error.status ||
      (error.status >= 500 && error.status !== 503) ||
      error.code === 'INVALID_RESPONSE')
  ) {
    const hint = write === '开户' ? '请勿重复提交，请联系管理员核实。' : '请用新密码重新登录确认。'
    return write + '结果无法确认，' + hint + (error.requestId ? ' 请求编号 ' + error.requestId : '')
  }
  if (error.status === 429)
    return error.retryAfter
      ? '请求过于频繁，请在 ' + error.retryAfter + ' 秒后再试'
      : '请求过于频繁，请稍后再试'
  return Object.hasOwn(messages, error.code)
    ? (messages[error.code] ?? error.message)
    : error.message
}
