import type { Page, Locator, Route } from '@playwright/test'
import type { components } from '../../src/types/generated/openapi'
import { expect, failure, type AuthApi } from './auth-api'
export type S = components['schemas']
export const btn = (p: Page | Locator, name: string) => p.getByRole('button', { name, exact: true })
export const box = (p: Page | Locator, name: string) =>
  p.getByRole('checkbox', { name, exact: true })
export const ok = (r: Route, data: unknown, status = 200) =>
  r.fulfill({ status, json: { code: 'SUCCESS', message: 'ok', data, request_id: 'rbac_45' } })
export const dept = '9007199254740996',
  role = '9007199254740998'
const stamp = '2026-12-11T01:00:00Z'
export const unit = {
  id: dept,
  name: '数据部',
  status: 1,
  description: null,
  version: 4,
  created_at: stamp,
  updated_at: stamp,
} satisfies S['DepartmentRow']
export const job = { ...unit, department_id: dept, id: role, name: '分析员' } satisfies S['RoleRow']
export const tree: S['PermissionMenu'][] = [
  {
    key: 'data_center',
    name: '数据中心',
    children: [
      {
        key: 'medical_institutions',
        name: '医疗机构',
        children: ['view', 'create', 'update', 'change_status'].map((key, i) => ({
          code: 'medical_institutions.' + key,
          name: ['查看机构', '新增机构', '编辑机构', '变更机构状态'][i]!,
          requires: i > 1 ? ['medical_institutions.view'] : [],
        })),
      },
      {
        key: 'ods',
        name: '原始数据管理',
        children: ['view', 'view_records', 'upload', 'reprocess', 'void'].map((key, i) => ({
          code: 'ods.' + key,
          name: ['查看概况', '查看原始数据', '上传文件', '重新处理', '作废'][i]!,
          requires: i ? ['ods.view'] : [],
        })),
      },
    ],
  },
]
export async function directory(page: Page, api: AuthApi) {
  api.signedIn = true
  const state = {
    departments: [{ ...unit }] as S['DepartmentRow'][],
    roles: [{ ...job }] as S['RoleRow'][],
    grants: [] as string[],
    invalid: ['ods.old'],
    occupied: false,
    failTree: false,
    reject: undefined as [number, string] | undefined,
    reads: [] as string[],
    writes: [] as { method: string; path: string; body: unknown }[],
  }
  await page.route(
    (url) => /^\/api\/v1\/(roles|departments|permissions)(\/|$)/.test(url.pathname),
    async (r) => {
      const req = r.request(),
        method = req.method(),
        url = new URL(req.url()),
        q = url.searchParams,
        path = url.pathname.slice(7)
      expect(api.signedIn).toBe(true)
      expect(url.origin).toBe('http://127.0.0.1:5178')
      expect(req.headers().authorization).toBeUndefined()
      expect(req.headers()['x-csrf-token']).toBe(
        method === 'GET' ? undefined : api.identity.csrf_token,
      )
      const isRole = path.startsWith('/roles')
      const rows = isRole ? state.roles : state.departments
      const item = rows.find((x) => x.id === path.split('/')[2])
      const detail = (row: S['DepartmentRow']) =>
        isRole
          ? { ...row, permission_codes: state.grants, invalid_permission_codes: state.invalid }
          : { ...row, role_count: 0, member_count: state.occupied ? 1 : 0 }
      if (method === 'GET') {
        state.reads.push(path + url.search)
        if (path === '/permissions/tree')
          return state.failTree ? failure(r, 503, 'DATABASE_UNAVAILABLE') : ok(r, tree)
        if (item) return ok(r, detail(item))
        expect(['/roles', '/departments']).toContain(path)
        const page = Number(q.get('page')),
          page_size = Number(q.get('page_size'))
        expect(page).toBeGreaterThan(0)
        expect([20, 100]).toContain(page_size)
        const data = rows.filter(
          (x) =>
            (!q.has('status') || String(x.status) === q.get('status')) &&
            (!q.has('department_id') ||
              ('department_id' in x && x.department_id === q.get('department_id'))),
        )
        return ok(r, {
          items: data.slice((page - 1) * page_size, page * page_size),
          page,
          page_size,
          total: data.length,
        })
      }
      const body = method === 'DELETE' ? null : req.postDataJSON()
      state.writes.push({ method, path: path + url.search, body })
      if (state.reject) return failure(r, ...state.reject)
      if (method === 'POST') {
        const added = { ...(isRole ? job : unit), ...body, id: '101', version: 1 }
        rows.unshift(added)
        return ok(r, detail(added), 201)
      }
      if (!item) throw Error(path)
      if (method === 'DELETE') {
        rows.splice(rows.indexOf(item), 1)
        return r.fulfill({ status: 204 })
      }
      expect(body.version).toBe(item.version)
      if (method === 'PUT') {
        state.grants = body.permission_codes
        state.invalid = []
      } else Object.assign(item, body)
      item.version++
      return ok(r, detail(item))
    },
  )
  return state
}
