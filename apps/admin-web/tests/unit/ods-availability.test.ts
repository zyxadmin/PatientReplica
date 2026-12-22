import { it, expect, vi } from 'vitest'
import { request, RequestError } from '@/utils/request'
import { startTask, invalidate } from '@/api/ods/write'

it('默认配置拒绝四种写操作，即使直接调用并提供有效前序也不发送', async () => {
  const controller = new AbortController()
  const session = { csrf: 'test', signal: controller.signal, lifetime: controller.signal }
  const send = vi.spyOn(request, 'json').mockRejectedValue(new Error('不应发请求'))
  try {
    const start: (
      action: 'retry' | 'rescan',
      id: string,
      s: typeof session,
      latest: string,
    ) => Promise<unknown> = startTask
    for (const op of [
      () => start('retry', '31', session, '61'),
      () => start('rescan', '31', session, '61'),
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

for (const [retry, rescan] of [
  [false, false],
  [true, false],
  [false, true],
  [true, true],
] as const) {
  it('请求层按独立配置放行，作废始终关闭：retry=' + retry + ', rescan=' + rescan, async () => {
    vi.stubEnv('VITE_ODS_RETRY_FAILED_ROWS', String(retry))
    vi.stubEnv('VITE_ODS_RESCAN', String(rescan))
    vi.resetModules()
    const { request: client } = await import('@/utils/request')
    const api = await import('@/api/ods/write')
    const send = vi.spyOn(client, 'json').mockRejectedValue(new Error('止于传输边界'))
    const { signal } = new AbortController()
    const session = { csrf: 'test', signal, lifetime: signal }
    const parent = '18446744073709551615'
    // 复用当前 startTask 调用约定，新增必校验的前序参数。
    const start: (
      action: 'retry' | 'rescan',
      id: string,
      s: typeof session,
      latest: string,
    ) => Promise<unknown> = api.startTask
    try {
      for (const [action, allowed, path] of [
        ['retry', retry, 'retry-failed-rows'],
        ['rescan', rescan, 'rescan'],
      ] as const) {
        send.mockClear()
        for (const invalid of ['', '0', '18446744073709551616', '1e5']) {
          await expect(start(action, '31', session, invalid)).rejects.toThrow()
        }
        expect(send).not.toHaveBeenCalled()
        await expect(start(action, '31', session, parent)).rejects.toThrow()
        expect.soft(send).toHaveBeenCalledTimes(allowed ? 1 : 0)
        if (allowed)
          expect
            .soft(send.mock.calls[0]?.[0].path)
            .toBe('/api/v1/ods/files/31/' + path + '?expected_latest_task_id=' + parent)
      }
      send.mockClear()
      for (const scope of ['file', 'batch'] as const)
        await expect(api.invalidate(scope, '31', '样例', session)).rejects.toThrow()
      expect(send).not.toHaveBeenCalled()
    } finally {
      send.mockRestore()
      vi.unstubAllEnvs()
      vi.resetModules()
    }
  })
}
