import { expect, it } from 'vitest'
import { odsId, recordPath } from '@/api/ods'
import { recordGuard, type Schema } from '@/api/ods/validate'
import { groupsFor, columnWindow } from '@/views/ods/columns'
import { id } from '@/utils/query'

it('ODS 接受无符号 64 位字符串，保持原模块 ID 限制', () => {
  expect(odsId('18446744073709551615')).toBe(true)
  expect(id('18446744073709551615')).toBe(false)
  for (const bad of [0, 9, '', '01', '0', '18446744073709551616', '1/2', '1.2', '-1'])
    expect(odsId(bad)).toBe(false)
})
it('游标编码、重复选列参数以及起始行互斥', () => {
  expect(recordPath('41', { column_nos: [3, 1] })).toBe(
    '/api/v1/ods/sheets/41/records?column_nos=3&column_nos=1',
  )
  expect(recordPath('41', { limit: 20, cursor: 'a+/=' })).toContain('limit=20&cursor=a%2B%2F%3D')
  expect(() => recordPath('1', { cursor: 'abc', start_row: 4 })).toThrow()
  for (const cols of [[0], [1, 1], [1.1]])
    expect(() => recordPath('41', { column_nos: cols })).toThrow()
})
const sample: Schema['RecordPage'] = {
  sheet_id: '41',
  sheet_name: '评估',
  data_domain: '评估',
  headers: [
    ['评估', null, null, '基础标识'],
    ['评分', '备注', '评分', '脱敏患者编号'],
  ],
  header_merges: ['A1:C1'],
  columns: [
    { column_no: 1, category: '评估', field_name: '评分' },
    { column_no: 3, category: '评估', field_name: '评分' },
  ],
  items: [
    { id: '51', row_no: 3, raw_data: ['001', null] },
    { id: '52', row_no: 4, raw_data: ['', '3.20'] },
  ],
  next_cursor: null,
}
it('按正式非连续选列示例核对列顺序、行号、原值类型和长度', () => {
  const accept = recordGuard('41', [3, 1], 2)
  expect(accept(sample)).toBe(true)
  for (const delta of [
    { columns: [...sample.columns].reverse() },
    { sheet_id: '42' },
    { items: [...sample.items].reverse() },
    ...[[1, null], ['001'], ['001', {}]].map((raw_data) => ({
      items: [{ ...sample.items[0], raw_data }],
    })),
  ])
    expect(accept({ ...sample, ...delta })).toBe(false)
  expect(recordGuard('41', [1, 3], 2, 4)(sample)).toBe(false)
})
it('合并区按原坐标投影，列组不按同名合并，跨 Z 列仍可定位', () => {
  expect(groupsFor(sample)).toEqual([{ key: 1, title: '评估', span: 2 }])
  const columns = [
    { column_no: 3, category: null, field_name: '评分' },
    { column_no: 4, category: '评估', field_name: null },
  ]
  expect(groupsFor({ ...sample, headers: [['评估', null, null, '评估']], columns })).toEqual([
    { key: 1, title: '评估', span: 1 },
    { key: 4, title: '评估', span: 1 },
  ])
  expect(
    groupsFor({
      header_merges: ['Z1:AB1'],
      headers: [],
      columns: [{ column_no: 28, category: '事件', field_name: null }],
    }),
  ).toEqual([{ key: 26, title: '事件', span: 1 }])
  expect(columnWindow(16384, 16384)).toHaveLength(32)
  expect(columnWindow(67, 65)).toEqual([65, 66, 67])
})

it('旧响应与显式空值兼容，两种公开原因及 UTC 时间合法，非法字段不能通过校验', async () => {
  const { fileDetail, task } = await import('@/api/ods/validate')
  const { mockRead } = await import('@/api/ods/sample')
  const get = (path: string) => mockRead(new URL('http://127.0.0.1:5178/api/v1/ods/' + path))
  const f = get('files/31'),
    t = get('import-tasks/61')
  expect(fileDetail(f)).toBe(true)
  expect(task(t)).toBe(true)
  expect(
    fileDetail({ ...f, latest_task_id: null, action_block_reason: null, recommended_action: null }),
  ).toBe(true)
  expect(task({ ...t, dispatch_error_code: null, next_dispatch_at: null })).toBe(true)
  for (const code of ['DISPATCH_EXHAUSTED', 'WAITING_TIMEOUT']) {
    expect(
      task({
        ...t,
        status: 4,
        started_at: null,
        total_rows: null,
        success_rows: 0,
        failed_rows: 0,
        processed_rows: 0,
        progress_percent: null,
        scan_complete: false,
        dispatch_error_code: code,
      }),
    ).toBe(true)
  }
  expect(
    task({
      ...t,
      status: 0,
      started_at: null,
      finished_at: null,
      next_dispatch_at: '2026-12-21T12:00:00Z',
    }),
  ).toBe(true)
  expect.soft(task({ ...t, dispatch_error_code: 'internal-trace' })).toBe(false)
  expect.soft(task({ ...t, next_dispatch_at: 'not-a-date' })).toBe(false)
  expect.soft(fileDetail({ ...f, latest_task_id: 9007199254740992 })).toBe(false)
  expect.soft(fileDetail({ ...f, latest_task_id: '18446744073709551616' })).toBe(false)
})
