import { id, timestamp, url } from '@/utils/query'
import type { components, operations, paths } from '@/types/generated/openapi'
import { isRecord, request } from '@/utils/request'

const root = '/api/v1/admin-users' satisfies keyof paths
const optionsPath = '/api/v1/admin-users/options' satisfies keyof paths
type Schema = components['schemas']
type List = operations['list_admin_users']
type Options = operations['list_admin_user_options']
type Detail = operations['get_admin_user']
export type AdminQuery = NonNullable<List['parameters']['query']>
type OptionQuery = NonNullable<Options['parameters']['query']>
export type AdminOption = Schema['AdminOption']
export type AdminDetail = Schema['AdminDetail']
export type AdminEdit = Schema['AdminEdit']
export type AdminStatus = Schema['AdminStatus']
export type AdminPage = Schema['AdminPage_AdminRow_']

function option(value: unknown): boolean {
  return (
    isRecord(value) &&
    id(value.id) &&
    typeof value.username === 'string' &&
    typeof value.real_name === 'string'
  )
}
function affiliation(v: unknown) {
  return isRecord(v) && id(v.id) && typeof v.name === 'string' && (v.status === 0 || v.status === 1)
}
function roleList(v: unknown) {
  return Array.isArray(v) && v.every(affiliation) && new Set(v.map((r) => r.id)).size === v.length
}
function listDepartment(v: unknown) {
  return isRecord(v) && affiliation(v) && roleList(v.roles)
}
function memberships(v: unknown) {
  return (
    Array.isArray(v) &&
    v.every(
      (m) =>
        isRecord(m) &&
        id(m.department_id) &&
        typeof m.department_name === 'string' &&
        (m.status === 0 || m.status === 1) &&
        roleList(m.roles),
    ) &&
    new Set(v.map((m) => m.department_id)).size === v.length
  )
}
function row(value: unknown, validDepartment: (v: unknown) => boolean): boolean {
  return (
    isRecord(value) &&
    option(value) &&
    Array.isArray(value.departments) &&
    value.departments.every(validDepartment) &&
    typeof value.is_admin === 'boolean' &&
    typeof value.version === 'number' &&
    Number.isInteger(value.version) &&
    value.version >= 1 &&
    value.version <= 4294967295 &&
    typeof value.phone === 'string' &&
    (value.email === null || typeof value.email === 'string') &&
    (value.created_by === null || id(value.created_by)) &&
    (value.created_by_name === null || typeof value.created_by_name === 'string') &&
    (value.status === 0 || value.status === 1) &&
    timestamp(value.created_at)
  )
}
function success(value: unknown) {
  return isRecord(value) &&
    value.code === 'SUCCESS' &&
    typeof value.message === 'string' &&
    isRecord(value.data)
    ? value.data
    : undefined
}
function page(value: unknown, query: AdminQuery, valid: (item: unknown) => boolean) {
  const data = success(value)
  return (
    data &&
    data.page === (query.page ?? 1) &&
    data.page_size === (query.page_size ?? 10) &&
    typeof data.total === 'number' &&
    Number.isSafeInteger(data.total) &&
    data.total >= 0 &&
    Array.isArray(data.items) &&
    data.items.length <= Math.min(data.total, data.page_size) &&
    data.items.every(valid)
  )
}
export async function listAdmins(query: AdminQuery, signal: AbortSignal) {
  type Response = List['responses'][200]['content']['application/json']
  const body = await request.get(
    url(root, query),
    (v): v is Response => !!page(v, query, (item) => row(item, listDepartment)),
    signal,
  )
  return body.data
}
export async function listCreators(query: OptionQuery, signal: AbortSignal) {
  type Response = Options['responses'][200]['content']['application/json']
  const body = await request.get(
    url(optionsPath, query),
    (v): v is Response => !!page(v, query, option),
    signal,
  )
  return body.data
}

type DetailBody = Detail['responses'][200]['content']['application/json']
function detailFor(userId: string) {
  return (v: unknown): v is DetailBody => {
    const data = success(v)
    return (
      !!data &&
      data.id === userId &&
      row(data, affiliation) &&
      memberships(data.memberships) &&
      timestamp(data.updated_at) &&
      timestamp(data.password_updated_at)
    )
  }
}
export async function getAdmin(userId: Detail['parameters']['path']['id'], signal: AbortSignal) {
  const body = await request.get(root + '/' + encodeURIComponent(userId), detailFor(userId), signal)
  return body.data
}
export async function saveAdmin(
  userId: string,
  body: AdminEdit | AdminStatus,
  csrf: string,
  signal: AbortSignal,
) {
  const path = root + '/' + encodeURIComponent(userId) + ('status' in body ? '/status' : '')
  const result = await request.json(
    { path, method: 'patch', csrf, signal, body },
    200,
    detailFor(userId),
  )
  return result.data
}
