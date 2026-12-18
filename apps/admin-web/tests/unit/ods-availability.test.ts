import { it, expect, vi } from 'vitest'
import { request, RequestError } from '@/utils/request'
import { startTask, invalidate } from '@/api/ods/write'

it('I8 暂缓四个写操作，直接调用请求封装也不发送', async () => {
  const controller = new AbortController()
  const session = { csrf: 'test', signal: controller.signal, lifetime: controller.signal }
  const send = vi.spyOn(request, 'json').mockRejectedValue(new Error('不应发请求'))
  try {
    for (const op of [
      () => startTask('retry', '31', session),
      () => startTask('rescan', '31', session),
      () => invalidate('file', '31', '样例', session),
      () => invalidate('batch', '22', '样例', session),
    ]) {
      await expect.soft(op()).rejects.toBeInstanceOf(RequestError)
    }
    expect(send).not.toHaveBeenCalled()
  } finally {
    send.mockRestore()
    controller.abort()
  }
})
it('I8 预览先校验后缀再查重，拒收不会新增批次、文件或任务', async () => {
  const controller = new AbortController()
  vi.stubGlobal('location', { origin: 'http://127.0.0.1:5178' })
  try {
    const { create, mockRead } = await import('@/api/ods/preview')
    const session = { csrf: 'test', signal: controller.signal, lifetime: controller.signal }
    const read = () => mockRead(new URL('http://127.0.0.1:5178/api/v1/ods/summary'))
    const send = (names: string[], key: string) =>
      create(
        { institution_id: '101', files: names.map((name) => new File(['same bytes'], name)) },
        key,
        session,
      )
    const receipt = await send(['ok.XLSX', 'old.xls', 'again.xlsx'], 'one')
    expect.soft(receipt).toMatchObject({
      accepted_count: 1,
      duplicate_count: 1,
      rejected_count: 1,
      files: [
        { index: 0, result: 'ACCEPTED' },
        { index: 1, result: 'REJECTED', reason_code: 'UNSUPPORTED_FILE_TYPE' },
        { index: 2, result: 'DUPLICATE' },
      ],
    })
    const before = read()
    expect(before).toMatchObject({ batch_count: 4, file_count: 5, waiting_task_count: 1 })
    await expect(send(['old.XLS'], 'two')).rejects.toMatchObject({
      status: 422,
      files: [{ index: 0, result: 'REJECTED', reason_code: 'UNSUPPORTED_FILE_TYPE' }],
    })
    expect(read()).toEqual(
      expect.objectContaining({ batch_count: 4, file_count: 5, waiting_task_count: 1 }),
    )
  } finally {
    controller.abort()
    vi.unstubAllGlobals()
  }
})
