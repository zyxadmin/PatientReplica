import type { Source } from '@/api/literatureSources'
import { RequestError } from '@/utils/request'

export const defaultApi = 'https://www.ebi.ac.uk/europepmc/webservices/rest'

// 与服务端规范化规则保持一致，避免浏览器自动折叠路径、隐藏凭据或改写主机。
// 只作显示和输入检查，解析结果与公网可达性由后端验证。
export function endpoint(value: string) {
  if (value.length > 1024 || /\s/.test(value)) return
  const match = /^https:\/\/([a-z0-9.-]+)(?::443)?((?:\/[a-z0-9._~-]+)*)\/?$/i.exec(value)
  if (!match?.[1] || match[2] === undefined) return
  const host = match[1].toLowerCase()
  const path = match[2]
  if (
    host.length > 253 ||
    !/\.[a-z]{2,63}$/.test(host) ||
    !host.split('.').every((part) => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(part)) ||
    /(?:^|\.)(?:localhost|local|internal|invalid|test|example|onion|home\.arpa|lan|localdomain)$/.test(
      host,
    ) ||
    path.split('/').some((part) => part === '.' || part === '..')
  )
    return
  return { host, base: 'https://' + host + path }
}

export function canEnable(source: Source, now: number) {
  const proof = source.last_test
  return (
    source.test_state === 'success' &&
    !!proof?.success &&
    !!proof.expires_at &&
    Date.parse(proof.expires_at) - Date.parse(proof.tested_at) === 900_000 &&
    Date.parse(proof.expires_at) > now &&
    !!endpoint(source.config.api_base_url)
  )
}

export function testLabel(source: Source, now: number) {
  switch (source.test_state) {
    case 'success':
      if (canEnable(source, now)) return '测试成功'
      return source.last_test?.expires_at && Date.parse(source.last_test.expires_at) <= now
        ? '已过期，请重新测试'
        : '记录无效，请重新测试'
    case 'failed':
      return '测试失败'
    case 'pending':
      return '正在测试'
    case 'unavailable':
      return '测试记录不可用'
    case 'untested':
      return '未测试'
  }
}

const reasons: Record<string, string> = {
  SOURCE_ADDRESS_INVALID: '地址无效，请检查官网和 API 基址是否为可访问的公网 HTTPS 地址。',
  SOURCE_BAD_RESPONSE: '来源返回无效或过大的响应，请检查服务是否兼容。',
  SOURCE_EGRESS_DISABLED: '服务端尚未确认出口隔离，请联系管理员。',
  SOURCE_STATE_UNAVAILABLE: '测试记录或限频服务暂不可用，请稍后重试。',
  SOURCE_TIMEOUT: '来源请求超时，请检查地址和超时设置。',
  SOURCE_UNAVAILABLE: '数据源服务暂不可用，请稍后重试。',
  SOURCE_NOT_FOUND: '数据源已不存在，请刷新列表。',
  VERSION_CONFLICT: '版本冲突，配置已变化，请核对最新配置。',
  TEST_REQUIRED: '测试记录无效，请重新测试连接后再启用。',
  TEST_SUPERSEDED: '已有更新的连接测试，请核对最新结果。',
}
export function explain(error: unknown) {
  if (!(error instanceof RequestError)) return '请求失败，请重试。'
  return (
    reasons[error.code] ??
    (error.status === 422 ? '配置无效，请检查名称、地址与超时范围。' : error.message)
  )
}
