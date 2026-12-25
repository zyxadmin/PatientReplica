import type { components, operations, paths } from '@/types/generated/openapi'
import { timestamp } from '@/utils/query'
import { isRecord, request } from '@/utils/request'

type Schema = components['schemas']
export type Source = Schema['SourceDetail']
export type Changes = Schema['ConfigChanges']
type List = operations['list_literature_sources']['responses'][200]['content']['application/json']
type Detail =
  operations['update_literature_source']['responses'][200]['content']['application/json']
type Probe = operations['test_literature_source']['responses'][200]['content']['application/json']
const root = '/api/v1/literature-sources' satisfies keyof paths

function dataOf(value: unknown) {
  if (
    isRecord(value) &&
    value.code === 'SUCCESS' &&
    typeof value.message === 'string' &&
    isRecord(value.data)
  )
    return value.data
}

function result(value: unknown) {
  return (
    isRecord(value) &&
    typeof value.success === 'boolean' &&
    typeof value.elapsed_ms === 'number' &&
    Number.isSafeInteger(value.elapsed_ms) &&
    value.elapsed_ms >= 0 &&
    timestamp(value.tested_at) &&
    (value.expires_at === null || timestamp(value.expires_at))
  )
}

function validSource(value: unknown) {
  if (!isRecord(value) || !isRecord(value.config)) return false
  const config = value.config
  return (
    value.source_type === 'europe_pmc' &&
    typeof value.id === 'string' &&
    /^[1-9]\d{0,19}$/.test(value.id) &&
    typeof value.version === 'number' &&
    Number.isSafeInteger(value.version) &&
    value.version > 0 &&
    typeof value.enabled === 'boolean' &&
    timestamp(value.created_at) &&
    timestamp(value.updated_at) &&
    (value.updated_by === null || typeof value.updated_by === 'string') &&
    typeof config.name === 'string' &&
    typeof config.remark === 'string' &&
    typeof config.website === 'string' &&
    typeof config.api_base_url === 'string' &&
    Number.isInteger(config.timeout_seconds) &&
    config.requests_per_second === 1 &&
    typeof value.test_state === 'string' &&
    ['unavailable', 'untested', 'pending', 'success', 'failed'].includes(value.test_state) &&
    (value.last_test === null || result(value.last_test))
  )
}

export async function listSources(signal: AbortSignal) {
  const response = await request.get(
    root,
    (value): value is List => {
      const items = dataOf(value)?.items
      return Array.isArray(items) && items.every(validSource)
    },
    signal,
  )
  return response.data.items
}

export async function updateSource(
  source: Source,
  change: { config: Changes } | { enabled: boolean },
  csrf: string,
  signal: AbortSignal,
) {
  const body: Schema['SourceEdit'] | Schema['SourceStatus'] = { version: source.version, ...change }
  const path = root + '/' + source.id + ('enabled' in change ? '/status' : '')
  const response = await request.json(
    { method: 'patch', path, csrf, signal, body },
    200,
    (value): value is Detail => {
      const data = dataOf(value)
      return (
        data?.id === source.id &&
        validSource(data) &&
        typeof data.version === 'number' &&
        data.version >= source.version &&
        ('enabled' in change
          ? data.enabled === change.enabled
          : !change.config.api_base_url || data.enabled === false)
      )
    },
  )
  return response.data
}

export async function testSource(source: Source, csrf: string, signal: AbortSignal) {
  const body: Schema['SourceVersion'] = { version: source.version }
  const response = await request.json(
    {
      method: 'post',
      path: root + '/' + source.id + '/test',
      csrf,
      signal,
      body,
      timeout: 25000,
    },
    200,
    (value): value is Probe => result(dataOf(value)),
  )
  return response.data
}
