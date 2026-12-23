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
