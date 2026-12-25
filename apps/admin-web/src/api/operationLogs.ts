import type { components, operations, paths } from '@/types/generated/openapi'
import { isRecord, request } from '@/utils/request'
import { id, timestamp, url } from '@/utils/query'

const root = '/api/v1/operation-logs' satisfies keyof paths
const definitions = '/api/v1/operation-logs/definitions' satisfies keyof paths
const summary = '/api/v1/operation-logs/summary' satisfies keyof paths
const detail = '/api/v1/operation-logs/{id}' satisfies keyof paths
type Schema = components['schemas']
type Query = NonNullable<operations['list_operation_logs']['parameters']['query']>
export type LogFilters = Omit<Query, 'page' | 'page_size' | 'snapshot_id'>
export type LogPage = Schema['LogPage']
export type LogDetail = Schema['LogDetail']
export type Definition = Schema['OperationDefinition']
export type LogSummary = Schema['LogSummary']

function count(v: unknown): v is number {
  return typeof v === 'number' && Number.isSafeInteger(v) && v >= 0
}
function validPage(data: Record<string, unknown>) {
  return count(data.total) && (data.total === 0 ? data.snapshot_id === null : id(data.snapshot_id))
}
function validRow(row: unknown) {
  return (
    isRecord(row) &&
    id(row.id) &&
    id(row.operator_id) &&
    typeof row.operator_name === 'string' &&
    (row.ip_address === null || typeof row.ip_address === 'string') &&
    typeof row.module === 'string' &&
    typeof row.action === 'string' &&
    typeof row.success === 'boolean' &&
    timestamp(row.created_at)
  )
}
function success(v: unknown) {
  return isRecord(v) && v.code === 'SUCCESS' && typeof v.message === 'string' ? v.data : undefined
}

export async function listLogs(query: Query, signal: AbortSignal) {
  const body = await request.get(
    url(root, query),
    (v): v is Schema['Success_LogPage_'] => {
      const data = success(v)
      return (
        isRecord(data) &&
        validPage(data) &&
        data.page === (query.page ?? 1) &&
        data.page_size === (query.page_size ?? 20) &&
        count(data.total) &&
        Array.isArray(data.items) &&
        data.items.length <= Math.min(data.total, data.page_size) &&
        data.items.every(validRow)
      )
    },
    signal,
  )
  return body.data
}
export async function getDefinitions(signal: AbortSignal) {
  const body = await request.get(
    definitions,
    (v): v is Schema['Success_list_OperationDefinition__'] => {
      const data = success(v)
      return (
        Array.isArray(data) &&
        data.every(
          (d) =>
            isRecord(d) &&
            [d.module, d.action, d.module_name, d.name].every(
              (s) => typeof s === 'string' && s.trim().length > 0,
            ),
        )
      )
    },
    signal,
  )
  return body.data
}
export async function getSummary(snapshot: LogSummary['snapshot_id'], signal: AbortSignal) {
  const query = { snapshot_id: snapshot } satisfies NonNullable<
    operations['get_operation_log_summary']['parameters']['query']
  >
  const body = await request.get(
    url(summary, query),
    (v): v is Schema['Success_LogSummary_'] => {
      const data = success(v)
      return (
        isRecord(data) &&
        validPage(data) &&
        timestamp(data.updated_at) &&
        count(data.success_count) &&
        count(data.failure_count) &&
        data.success_count + data.failure_count === data.total &&
        Array.isArray(data.top_modules) &&
        data.top_modules.length <= 5 &&
        data.top_modules.every(
          (m) =>
            isRecord(m) &&
            typeof m.module === 'string' &&
            typeof m.module_name === 'string' &&
            count(m.count) &&
            m.count > 0,
        ) &&
        Array.isArray(data.recent_operators) &&
        data.recent_operators.length <= 5 &&
        data.recent_operators.every(
          (o) =>
            isRecord(o) &&
            id(o.operator_id) &&
            typeof o.operator_name === 'string' &&
            timestamp(o.last_operated_at) &&
            count(o.count) &&
            o.count > 0,
        )
      )
    },
    signal,
  )
  return body.data
}

function validInstitution(value: unknown): value is Schema['InstitutionSnapshot'] {
  return (
    isRecord(value) &&
    typeof value.id === 'string' &&
    /^[1-9]\d{0,19}$/.test(value.id) &&
    typeof value.institution_code === 'string' &&
    /^MI\d{6}$/.test(value.institution_code) &&
    typeof value.institution_name === 'string' &&
    value.institution_name.trim().length > 0 &&
    Array.from(value.institution_name).length <= 128
  )
}

function validAccount(value: unknown): value is Schema['AccountChange'] {
  return (
    isRecord(value) &&
    id(value.id) &&
    Object.keys(value).every((key) =>
      ['id', 'changed_fields', 'is_admin', 'status'].includes(key),
    ) &&
    (value.changed_fields == null ||
      (Array.isArray(value.changed_fields) &&
        value.changed_fields.every(
          (field) => field === 'real_name' || field === 'phone' || field === 'email',
        ))) &&
    (value.is_admin == null || typeof value.is_admin === 'boolean') &&
    (value.status == null || value.status === 0 || value.status === 1)
  )
}

function validDirectory(value: unknown) {
  return (
    isRecord(value) &&
    id(value.id) &&
    (value.name == null || typeof value.name === 'string') &&
    (value.status == null || value.status === 0 || value.status === 1) &&
    (value.changed_fields == null ||
      (Array.isArray(value.changed_fields) &&
        value.changed_fields.every((x) => x === 'name' || x === 'description'))) &&
    [value.added, value.removed].every(
      (list) => list == null || (Array.isArray(list) && list.every((x) => typeof x === 'string')),
    )
  )
}
function validMembership(value: unknown) {
  return (
    isRecord(value) &&
    id(value.id) &&
    [
      value.added_departments,
      value.removed_departments,
      value.added_roles,
      value.removed_roles,
    ].every((list) => Array.isArray(list) && list.every(id))
  )
}

function auditHost(value: unknown) {
  return (
    value === null ||
    (typeof value === 'string' &&
      value.length <= 253 &&
      /\.[a-z]{2,63}$/.test(value) &&
      value.split('.').every((part) => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(part)))
  )
}

const sourceFlags = [
  'before_enabled',
  'after_enabled',
  'api_changed',
  'website_changed',
  'name_changed',
  'remark_changed',
] as const
const sourceHosts = ['before_host', 'after_host', 'before_website', 'after_website'] as const
const sourceVersions = ['before_version', 'after_version'] as const
const sourceTimeouts = ['before_timeout', 'after_timeout'] as const
const sourceKeys = new Set<string>([
  'id',
  ...sourceFlags,
  ...sourceHosts,
  ...sourceVersions,
  ...sourceTimeouts,
] satisfies (keyof Schema['SourceChange'])[])

function validSourceChange(value: unknown): value is Schema['SourceChange'] {
  return (
    isRecord(value) &&
    Object.keys(value).every((key) => sourceKeys.has(key)) &&
    typeof value.id === 'string' &&
    id(value.id) &&
    BigInt(value.id) <= 9223372036854775807n &&
    sourceFlags.every((key) => typeof value[key] === 'boolean') &&
    sourceHosts.every((key) => auditHost(value[key])) &&
    sourceVersions.every(
      (key) => count(value[key]) && value[key] > 0 && value[key] <= 2147483647,
    ) &&
    sourceTimeouts.every((key) => count(value[key]) && value[key] >= 3 && value[key] <= 20)
  )
}

const diseaseFlags = [
  'name_changed',
  'aliases_changed',
  'keywords_changed',
  'after_enabled',
] as const
const diseaseKeys = new Set<string>([
  'id',
  'before_enabled',
  ...diseaseFlags,
] satisfies (keyof Schema['DiseaseChange'])[])
function validDiseaseEvent(entry: Record<string, unknown>) {
  const change = entry.disease
  if (change == null) return true
  if (
    !entry.success ||
    entry.module !== 'literature_diseases' ||
    entry.details !== null ||
    entry.source != null ||
    entry.account != null ||
    entry.membership != null ||
    entry.institution != null ||
    entry.directory != null ||
    !isRecord(change) ||
    !Object.keys(change).every((key) => diseaseKeys.has(key)) ||
    typeof change.id !== 'string' ||
    !id(change.id) ||
    BigInt(change.id) > 9223372036854775807n ||
    !diseaseFlags.every((key) => typeof change[key] === 'boolean')
  )
    return false
  if (entry.action === 'literature_diseases.create') return change.before_enabled === null
  if (typeof change.before_enabled !== 'boolean') return false
  if (entry.action === 'literature_diseases.update') return true
  if (change.name_changed || change.aliases_changed || change.keywords_changed) return false
  return entry.action === 'literature_diseases.enable'
    ? !change.before_enabled && change.after_enabled === true
    : entry.action === 'literature_diseases.disable' &&
        change.before_enabled &&
        change.after_enabled === false
}

function validSourceEvent(entry: Record<string, unknown>) {
  const value = entry.source
  if (value == null) return true
  if (
    !entry.success ||
    entry.module !== 'literature_sources' ||
    entry.details !== null ||
    !validSourceChange(value) ||
    entry.account != null ||
    entry.membership != null ||
    entry.institution != null ||
    entry.directory != null ||
    entry.disease != null
  )
    return false
  if (
    value.after_version !==
    value.before_version + (entry.action === 'literature_sources.test' ? 0 : 1)
  )
    return false
  if (!value.api_changed && value.before_host !== value.after_host) return false
  if (!value.website_changed && value.before_website !== value.after_website) return false
  if (entry.action === 'literature_sources.update')
    return value.api_changed ? !value.after_enabled : value.before_enabled === value.after_enabled
  if (
    value.api_changed ||
    value.website_changed ||
    value.name_changed ||
    value.remark_changed ||
    value.before_timeout !== value.after_timeout
  )
    return false
  switch (entry.action) {
    case 'literature_sources.enable':
      return !value.before_enabled && value.after_enabled
    case 'literature_sources.disable':
      return value.before_enabled && !value.after_enabled
    case 'literature_sources.test':
      return value.before_enabled === value.after_enabled
    default:
      return false
  }
}

export async function getLog(
  logId: operations['get_operation_log']['parameters']['path']['id'],
  signal: AbortSignal,
) {
  const body = await request.get(
    detail.replace('{id}', encodeURIComponent(logId)),
    (v): v is Schema['Success_LogDetail_'] => {
      const data = success(v)
      if (
        !isRecord(data) ||
        !validRow(data) ||
        !validSourceEvent(data) ||
        !validDiseaseEvent(data) ||
        data.id !== logId ||
        typeof data.request_id !== 'string' ||
        (data.account != null && !validAccount(data.account)) ||
        (data.directory != null && !validDirectory(data.directory)) ||
        (data.membership != null && !validMembership(data.membership)) ||
        (data.institution != null && !validInstitution(data.institution))
      )
        return false
      const d = data.details
      if (d === null) return true
      if (!isRecord(d)) return false
      if (!data.success) {
        return (
          Object.keys(d).length === 2 &&
          typeof d.error_code === 'string' &&
          !!d.error_code.trim() &&
          typeof d.error_message === 'string' &&
          !!d.error_message.trim()
        )
      }
      return (
        data.action === 'admin_users.create' &&
        !('error_code' in d || 'error_message' in d) &&
        id(d.id) &&
        typeof d.username === 'string' &&
        typeof d.real_name === 'string'
      )
    },
    signal,
  )
  return body.data
}
