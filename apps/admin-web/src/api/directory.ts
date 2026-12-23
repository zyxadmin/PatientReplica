import type { components, operations, paths } from '@/types/generated/openapi'
import { isRecord, request, RequestError } from '@/utils/request'
import { id, timestamp, url } from '@/utils/query'

type S = components['schemas']
const roots = { roles: '/api/v1/roles', departments: '/api/v1/departments' } satisfies Record<
  string,
  keyof paths
>
export type Kind = keyof typeof roots
export type Department = S['DepartmentRow']
export type Role = S['RoleRow']
export type Detail = S['DepartmentDetail'] | S['RoleDetail']
export type PermissionMenu = S['PermissionMenu']
export type Membership = S['Membership']
type Query = NonNullable<operations['list_roles']['parameters']['query']>
type PageBody = S['Success_AdminPage_RoleRow__'] | S['Success_AdminPage_DepartmentRow__']
type DetailBody = S['Success_RoleDetail_'] | S['Success_DepartmentDetail_']
const text = (v: unknown): v is string => typeof v === 'string' && !!v.trim()
const count = (v: unknown): v is number =>
  typeof v === 'number' && Number.isSafeInteger(v) && v >= 0
const strings = (v: unknown): v is string[] =>
  Array.isArray(v) && v.every(text) && new Set(v).size === v.length
function dataOf(v: unknown) {
  return isRecord(v) && v.code === 'SUCCESS' && typeof v.message === 'string' ? v.data : undefined
}
function row(v: unknown, kind: Kind) {
  return (
    isRecord(v) &&
    id(v.id) &&
    text(v.name) &&
    (v.description === null || typeof v.description === 'string') &&
    (v.status === 0 || v.status === 1) &&
    count(v.version) &&
    v.version > 0 &&
    v.version <= 4294967295 &&
    timestamp(v.created_at) &&
    timestamp(v.updated_at) &&
    (kind === 'roles' ? id(v.department_id) : !('department_id' in v))
  )
}
export async function listDirectory(kind: Kind, q: Query, signal: AbortSignal) {
  const body = await request.get(
    url(roots[kind], q),
    (v): v is PageBody => {
      const d = dataOf(v)
      return (
        isRecord(d) &&
        count(d.total) &&
        d.page === q.page &&
        d.page_size === q.page_size &&
        Array.isArray(d.items) &&
        d.items.length <= Math.min(d.total, q.page_size ?? 20) &&
        d.items.every((item) => row(item, kind))
      )
    },
    signal,
  )
  return body.data
}
export async function options(kind: 'departments', signal: AbortSignal): Promise<Department[]>
export async function options(kind: 'roles', signal: AbortSignal): Promise<Role[]>
export async function options(kind: Kind, signal: AbortSignal) {
  const items: (Role | Department)[] = []
  const ids = new Set<string>()
  for (let page = 1; ; page++) {
    const result = await listDirectory(kind, { page, page_size: 100 }, signal)
    for (const item of result.items) {
      if (ids.has(item.id)) throw new RequestError('目录已变化，请重新加载', 'INVALID_RESPONSE')
      ids.add(item.id)
      items.push(item)
    }
    if (items.length >= result.total) return items
    if (!result.items.length) throw new RequestError('目录不完整，请重新加载', 'INVALID_RESPONSE')
  }
}
function checkDetail(kind: Kind, target?: string) {
  return (v: unknown): v is DetailBody => {
    const d = dataOf(v)
    return (
      isRecord(d) &&
      row(d, kind) &&
      (!target || target === d.id) &&
      (kind === 'roles'
        ? strings(d.permission_codes) && strings(d.invalid_permission_codes)
        : count(d.member_count) && count(d.role_count))
    )
  }
}
export async function getDetail(kind: Kind, target: string, signal: AbortSignal) {
  return (
    await request.get(
      roots[kind] + '/' + encodeURIComponent(target),
      checkDetail(kind, target),
      signal,
    )
  ).data
}
export type Action =
  | { method: 'post'; body: S['DepartmentCreate'] | S['RoleCreate'] }
  | { method: 'patch'; id: string; body: S['DirectoryEdit'] }
  | { method: 'put'; id: string; body: S['PermissionEdit'] }
  | { method: 'delete'; id: string; version: number }
export async function writeDirectory(
  kind: Kind,
  action: Action,
  csrf: string,
  signal: AbortSignal,
) {
  const target = 'id' in action ? action.id : undefined
  const path = roots[kind] + (target ? '/' + encodeURIComponent(target) : '')
  if (action.method === 'delete')
    return request.empty({
      path: url(path, { version: action.version }),
      method: 'delete',
      csrf,
      signal,
    })
  const result = await request.json(
    {
      method: action.method,
      path: action.method === 'put' ? path + '/permissions' : path,
      body: action.body,
      csrf,
      signal,
    },
    action.method === 'post' ? 201 : 200,
    checkDetail(kind, target),
  )
  return result.data
}
function branch(value: unknown): value is { key: string; name: string; children: unknown[] } {
  return (
    isRecord(value) &&
    Object.keys(value).length === 3 &&
    text(value.key) &&
    text(value.name) &&
    Array.isArray(value.children) &&
    value.children.length > 0
  )
}
function validTree(menus: unknown) {
  if (!Array.isArray(menus) || !menus.length) return false
  const menuKeys = new Set<string>()
  const branchKeys = new Set<string>()
  const deps = new Map<string, string[]>()
  for (const menu of menus) {
    if (!branch(menu) || menuKeys.has(menu.key)) return false
    menuKeys.add(menu.key)
    branchKeys.add(menu.key)
    const groupKeys = new Set<string>()
    for (const group of menu.children) {
      if (!branch(group) || groupKeys.has(group.key)) return false
      groupKeys.add(group.key)
      branchKeys.add(group.key)
      for (const leaf of group.children) {
        if (
          !isRecord(leaf) ||
          Object.keys(leaf).length !== 3 ||
          !text(leaf.name) ||
          !text(leaf.code) ||
          deps.has(leaf.code) ||
          !strings(leaf.requires)
        )
          return false
        deps.set(leaf.code, leaf.requires)
      }
    }
  }
  // 在完整目录上核对，避免先出现的操作码和后续菜单或模块键重名。
  for (const key of branchKeys) if (deps.has(key)) return false
  // 每轮只移除已满足前置的项，剩余项表示未知依赖或环。
  const known = new Set<string>()
  while (deps.size) {
    const before = deps.size
    for (const [code, requires] of deps)
      if (requires.every((x) => known.has(x))) {
        known.add(code)
        deps.delete(code)
      }
    if (before === deps.size) return false
  }
  return true
}
export async function getTree(signal: AbortSignal) {
  return (
    await request.get(
      '/api/v1/permissions/tree',
      (v): v is S['Success_list_PermissionMenu__'] => validTree(dataOf(v)),
      signal,
    )
  ).data
}
