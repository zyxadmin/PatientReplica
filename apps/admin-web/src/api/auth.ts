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

function permissions(value: unknown): value is Schema['MyPermissions'] {
  return (
    isRecord(value) &&
    typeof value.is_admin === 'boolean' &&
    Array.isArray(value.permissions) &&
    value.permissions.every(
      (code, index, codes) => nonempty(code) && (index === 0 || codes[index - 1] < code),
    )
  )
}
function profile(value: unknown): value is Schema['AdminProfile'] {
  return (
    isRecord(value) &&
    nonempty(value.id) &&
    nonempty(value.real_name) &&
    nonempty(value.username) &&
    nonempty(value.phone) &&
    (value.email === null || typeof value.email === 'string') &&
    typeof value.status === 'number' &&
    nonempty(value.password_updated_at) &&
    Number.isFinite(Date.parse(value.password_updated_at)) &&
    nonempty(value.created_at)
  )
}
export const authApi = {
  permissions: (signal: AbortSignal) =>
    read('/api/v1/admin-users/me/permissions', 'get', 200, permissions, signal),
  profile: (signal: AbortSignal) => read('/api/v1/admin-users/me', 'get', 200, profile, signal),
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
  AUTH_FORBIDDEN: '没有操作权限',
  CURRENT_PASSWORD_INVALID: '当前密码错误',
  PASSWORD_UNCHANGED: '新密码不能与当前密码相同',
  CAPTCHA_INVALID: '验证码有误或已失效，请输入新图中的字符',
  INVALID_DEPARTMENT: '部门不可用，请重新选择。',
  INVALID_ROLE: '角色已停用或与部门不匹配，请重新选择。',
  COMMON_VALIDATION_ERROR: '请检查填写内容的格式和长度',
  AUTH_DEPENDENCY_UNAVAILABLE: '服务暂不可用，请稍后再试',
}
export function uncertainWrite(error: unknown) {
  return (
    !(error instanceof RequestError) ||
    !error.status ||
    error.status >= 500 ||
    error.code === 'INVALID_RESPONSE'
  )
}
export function needsAccountCheck(error: unknown) {
  return (
    uncertainWrite(error) ||
    (error instanceof RequestError && error.status === 409 && error.code === 'WRITE_CONFLICT')
  )
}
export function explain(error: unknown, write?: '开户' | '改密') {
  if (write === '开户' && needsAccountCheck(error)) {
    const reason = uncertainWrite(error) ? '开户结果无法确认。' : '开户遇到并发写入冲突。'
    const id = error instanceof RequestError ? error.requestId : undefined
    return (
      reason +
      '请关闭窗口并刷新列表，按用户名核实。确认未创建后，再用新验证码开户。' +
      (id ? ' 请求编号 ' + id : '')
    )
  }
  if (!(error instanceof RequestError)) return '请求失败'
  if (write === '改密' && error.status !== 503 && uncertainWrite(error)) {
    return (
      '改密结果无法确认，请用新密码重新登录确认。' +
      (error.requestId ? ' 请求编号 ' + error.requestId : '')
    )
  }
  if (error.status === 429)
    return error.retryAfter
      ? '请求过于频繁，请在 ' + error.retryAfter + ' 秒后再试'
      : '请求过于频繁，请稍后再试'
  return Object.hasOwn(messages, error.code)
    ? (messages[error.code] ?? error.message)
    : error.message
}
