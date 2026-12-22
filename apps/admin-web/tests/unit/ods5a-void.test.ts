import { afterEach, expect, it, vi } from 'vitest'
import { exampleId, mockRead } from '../../src/api/ods/sample'
import type { Schema } from '@/api/ods'

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  vi.resetModules()
})
const origin = 'http://127.0.0.1:5178'
const path = '/api/v1/ods/'
const file = mockRead(new URL(path + 'files/31', origin))
const batch = mockRead(new URL(path + 'import-batches/' + exampleId, origin))
if (!('file_hash' in file) || !('batch_no' in batch)) throw Error('缺少样例')
const text = '行'.repeat(254) + '🍀'
const voided: Schema['FileDetail'] = {
  ...file,
  id: exampleId,
  voided_at: file.updated_at,
  voided_by: '测试员',
  void_reason: text,
  recommended_action: null,
  action_block_reason: 'VOIDED',
}
const all: Schema['BatchDetail'] = {
  ...batch,
  file_count: 0,
  status: 6,
  total_rows: 0,
  success_rows: 0,
  failed_rows: 0,
}
async function setup(single: boolean, whole: boolean, mock = false, simulation?: boolean) {
  vi.stubEnv('VITE_ODS_VOID_FILE', String(single))
  vi.stubEnv('VITE_ODS_VOID_BATCH', String(whole))
  vi.stubEnv('VITE_ODS_MOCK', String(mock))
  vi.stubEnv('VITE_ODS_MOCK_VOID', simulation === undefined ? undefined : String(simulation))
  vi.resetModules()
  const { request } = await import('@/utils/request')
  const { invalidate } = await import('@/api/ods/write')
  const controller = new AbortController()
  const session = { csrf: 'test-token', signal: controller.signal, lifetime: controller.signal }
  // 只替换传输，仍由生产回执校验器决定是否接受。
  const send = vi.spyOn(request, 'json').mockImplementation(async (opts, status, guard) => {
    const body = {
      code: 'SUCCESS',
      message: 'ok',
      request_id: 'test',
      data: opts.path.includes('/files/') ? voided : all,
    }
    if (status !== 200 || !guard(body)) throw Error('拒绝合同回执')
    return body
  })
  return { send, session, invalidate, controller }
}
for (const single of [true, false])
  for (const whole of [true, false]) {
    it('独立能力与请求合同：单文件 ' + single + '，整批 ' + whole, async () => {
      const { send, session, invalidate } = await setup(single, whole)
      for (const [scope, allowed, resource, result] of [
        ['file', single, 'files', voided],
        ['batch', whole, 'import-batches', all],
      ] as const) {
        send.mockClear()
        const action = invalidate(scope, exampleId, ' \t' + text + '　\n', session)
        if (!allowed) {
          await expect(action).rejects.toThrow()
          expect(send).not.toHaveBeenCalled()
          continue
        }
        await expect(action).resolves.toMatchObject(result)
        expect(send).toHaveBeenCalledTimes(1)
        const [options, code, guard] = send.mock.calls[0]!
        expect(options).toMatchObject({
          method: 'post',
          path: path + resource + '/' + exampleId + '/void',
          csrf: session.csrf,
          signal: session.signal,
        })
        expect(options.body).toEqual({ void_reason: text })
        expect(code).toBe(200)
        const accepts = (changes: Record<string, unknown>) =>
          guard({
            code: 'SUCCESS',
            message: 'ok',
            data: { ...result, ...changes },
            request_id: 'test',
          })
        for (const bad of [
          { id: '31' },
          ...(scope === 'file'
            ? [
                { voided_at: null },
                { voided_by: null },
                { void_reason: null },
                { void_reason: ' ' },
                { recommended_action: 'RESCAN' },
                { action_block_reason: 'NO_ACTION' },
              ]
            : [{ status: 2 }, { file_count: 1 }, { success_rows: 1, total_rows: 1 }]),
        ])
          expect.soft(accepts(bad)).toBe(false)
      }
    })
  }
it('非法 ID、纯空白与超长原因在传输前被拒绝', async () => {
  const { send, session, invalidate } = await setup(true, true)
  for (const scope of ['file', 'batch'] as const) {
    for (const id of ['0', '18446744073709551616', '1e4', '-2'])
      await expect(invalidate(scope, id, '虚构', session)).rejects.toThrow()
    for (const reason of ['', '　 \t\n', '🍀'.repeat(256)])
      await expect(invalidate(scope, exampleId, reason, session)).rejects.toThrow()
  }
  expect(send).not.toHaveBeenCalled()
})
it('开发预览显式关闭作废，不继承真实能力，也不发送网络请求', async () => {
  vi.stubGlobal('location', { origin })
  const { send, session, invalidate } = await setup(true, true, true, false)
  await expect(invalidate('file', '31', '虚构', session)).rejects.toThrow()
  await expect(invalidate('batch', exampleId, '虚构', session)).rejects.toThrow()
  expect(send).not.toHaveBeenCalled()
})
it('预览作废配置缺省时，普通上传仍等待，两个作废操作均关闭', async () => {
  vi.stubGlobal('location', { origin })
  const { send, session, invalidate } = await setup(true, true, true)
  expect(import.meta.env.VITE_ODS_MOCK_VOID).toBeUndefined()
  const { create, mockRead: read } = await import('@/api/ods/preview')
  const receipt = await create(
    { institution_id: '101', files: [new File(['synthetic'], 'synthetic.xlsx')] },
    'waiting',
    session,
  )
  const item = receipt.files[0]
  if (item?.result !== 'ACCEPTED') throw Error('预览未受理')
  const get = (suffix: string) => read(new URL(path + suffix, origin))
  expect(get('files/' + item.file_id)).toMatchObject({ status: 0, voided_at: null })
  expect(get('import-batches/' + receipt.batch_id)).toMatchObject({ status: 0 })
  expect(get('import-tasks/' + item.task_id)).toMatchObject({ status: 0, finished_at: null })
  await expect(invalidate('file', '31', '虚构', session)).rejects.toThrow()
  await expect(invalidate('batch', exampleId, '虚构', session)).rejects.toThrow()
  expect(get('summary')).toMatchObject({ file_count: 5, batch_count: 4 })
  expect(send).not.toHaveBeenCalled()
})
it('单开虚构作废开关不会放行任一真实写入', async () => {
  vi.stubGlobal('location', { origin })
  const { send, session, invalidate } = await setup(false, false, false, true)
  await expect(invalidate('file', '31', '虚构', session)).rejects.toThrow()
  await expect(invalidate('batch', exampleId, '虚构', session)).rejects.toThrow()
  expect(send).not.toHaveBeenCalled()
})
it('预览保留旧回执，同机构新键重传，退出清除作废状态', async () => {
  vi.stubGlobal('location', { origin })
  const { send, session, invalidate, controller } = await setup(false, false, true, true)
  const { create, mockRead: read } = await import('@/api/ods/preview')
  const input = { institution_id: '101', files: [new File(['synthetic'], 'synthetic.xlsx')] }
  const first = await create(input, 'first', session)
  const item = first.files[0]
  if (item?.result !== 'ACCEPTED') throw Error('预览未受理')
  const get = (suffix: string) => read(new URL(path + suffix, origin))
  await expect(create(input, 'duplicate', session)).rejects.toMatchObject({ status: 409 })
  await invalidate('file', item.file_id, '虚构', session)
  expect(get('files/' + item.file_id)).toMatchObject({
    action_block_reason: 'VOIDED',
    void_reason: '虚构',
  })
  await expect(create(input, 'first', session)).resolves.toEqual(first)
  const again = await create(input, 'second', session)
  expect(again.batch_id).not.toBe(first.batch_id)
  expect(again.files[0]).toMatchObject({
    result: 'ACCEPTED',
    file_id: expect.not.stringMatching(new RegExp('^' + item.file_id + '$')),
  })
  expect(get('import-batches/' + first.batch_id)).toMatchObject({ status: 6, file_count: 0 })
  expect(send).not.toHaveBeenCalled()
  controller.abort()
  expect(get('summary')).toMatchObject({ file_count: 4, batch_count: 3 })
})
it('预览重复作废、活动目标拒绝，整批保留之前已作废的文件', async () => {
  vi.stubGlobal('location', { origin })
  const { send, session, invalidate } = await setup(false, false, true, true)
  const { mockRead: read } = await import('@/api/ods/preview')
  const get = (suffix: string) => read(new URL(path + suffix, origin))
  const before = get('summary')
  await expect(invalidate('batch', '22', '虚构', session)).rejects.toMatchObject({
    status: 409,
    code: 'ODS_ACTIVE_TASK',
  })
  expect(get('summary')).toEqual(expect.objectContaining({ file_count: 4, batch_count: 3 }))
  expect(before).toMatchObject({ file_count: 4, batch_count: 3 })
  await invalidate('file', '31', '第一次', session)
  const previous = get('files/31')
  expect(get('summary')).toMatchObject({
    file_count: 3,
    success_rows: 240,
    failed_rows: 0,
    warning_count: 0,
  })
  await invalidate('batch', exampleId, '第二次', session)
  expect(get('files/31')).toEqual(previous)
  expect(get('files/32')).toMatchObject({ void_reason: '第二次', status: 2 })
  expect(get('summary')).toMatchObject({ file_count: 2, batch_count: 2, success_rows: 160 })
  for (const [scope, id] of [
    ['file', '31'],
    ['batch', exampleId],
  ] as const)
    await expect(invalidate(scope, id, '重复', session)).rejects.toMatchObject({
      status: 409,
      code: 'ODS_ALREADY_VOIDED',
    })
  expect(send).not.toHaveBeenCalled()
})
