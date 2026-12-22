import type { Page, Request, Route } from '@playwright/test'
import type { components } from '../../src/types/generated/openapi'
import { exampleId, mockRead } from '../../src/api/ods/sample'
import { prefix, expect, success } from './ods-api'

type Schema = components['schemas']
export type Task = Schema['ImportTask']
export const filePath = prefix + '/files/31'
export const batchPath = prefix + '/import-batches/' + exampleId
export const fileURL = '/ods?batch=' + exampleId + '&file=31'
export const parentId = '18446744073709551610'
export const childId = '18446744073709551611'
export const start = '2026-12-21T03:04:05Z'
export const end = '2026-12-21T03:14:15Z'

export function sample(path: string) {
  return mockRead(new URL(path, 'http://127.0.0.1:5178'))
}
const file = sample(filePath)
const first = sample(prefix + '/import-tasks/61')
if (!('file_hash' in file) || !('task_type' in first)) throw Error('缺少文件与任务样例')
export const original: Task = { ...first, id: parentId }
export const pending: Task = {
  ...original,
  id: childId,
  parent_task_id: parentId,
  task_type: 1,
  retry_count: 1,
  status: 0,
  created_at: start,
  started_at: null,
  finished_at: null,
  scan_complete: false,
  total_rows: 2,
  processed_rows: 0,
  success_rows: 0,
  failed_rows: 0,
  progress_percent: 0,
  next_dispatch_at: '2026-12-21T03:05:06Z',
  dispatch_error_code: null,
}
export const done: Task = {
  ...pending,
  status: 2,
  started_at: start,
  finished_at: end,
  next_dispatch_at: null,
  scan_complete: true,
  processed_rows: 2,
  success_rows: 2,
  progress_percent: 100,
}
export const detail: Schema['FileDetail'] = {
  ...file,
  latest_task_id: parentId,
  recommended_action: 'RETRY_FAILED_ROWS',
  action_block_reason: null,
}

export function button(page: Page, name: string) {
  return page.getByRole('button', { name, exact: true })
}
export function history(page: Page) {
  return page.getByLabel('导入任务列表', { exact: true })
}
export async function openFile(page: Page, url = fileURL) {
  await page.goto(url)
  await expect(page.getByRole('heading', { name: detail.file_name })).toBeVisible()
}
export async function confirm(page: Page) {
  const action = button(page, '重新导入')
  await expect(action).toBeEnabled()
  await action.click()
  const send = page.getByRole('dialog').getByRole('button', { name: '确认重新导入' })
  await expect(send).toBeEnabled()
  return send
}

// 每个页面独占模拟快照。接口的变化由具体测试安排，夹具不计算建议、状态或统计。
export async function scenario(page: Page) {
  const state = {
    file: { ...detail },
    tasks: [{ ...original }],
    writes: [] as Request[],
    reads: [] as URL[],
    post: async (r: Route) => {
      await r.abort('failed')
    },
  }
  await page.route('**/api/v1/ods/**', async (r) => {
    const req = r.request(),
      url = new URL(req.url())
    const path = url.pathname
    expect(url.origin).toBe('http://127.0.0.1:5178')
    if (req.method() !== 'GET') {
      state.writes.push(req)
      expect(req.method()).toBe('POST')
      expect([filePath + '/retry-failed-rows', filePath + '/rescan']).toContain(path)
      return state.post(r)
    }
    state.reads.push(url)
    expect(req.headers()['x-csrf-token']).toBeUndefined()
    if (path === filePath) return success(r, state.file)
    if (path === filePath + '/tasks') {
      const page = Number(url.searchParams.get('page') || 1)
      const page_size = Number(url.searchParams.get('page_size') || 20)
      return success(r, {
        page,
        page_size,
        total: state.tasks.length,
        items: state.tasks.slice((page - 1) * page_size, page * page_size),
      })
    }
    if (path.startsWith(prefix + '/import-tasks/')) {
      const task = state.tasks.find((t) => path === prefix + '/import-tasks/' + t.id)
      if (task) return success(r, task)
    }
    return r.fallback()
  })
  return state
}
export type Scenario = Awaited<ReturnType<typeof scenario>>
export function activate(s: Scenario, task: Task = pending) {
  s.tasks.unshift(task)
  s.file = {
    ...s.file,
    latest_task_id: task.id,
    status: task.status,
    recommended_action: null,
    action_block_reason: 'ACTIVE_TASK',
  }
}
export function readCount(s: Scenario, path: string) {
  return s.reads.filter((url) => url.pathname === path).length
}
export function taskPath(id = childId) {
  return prefix + '/import-tasks/' + id
}
