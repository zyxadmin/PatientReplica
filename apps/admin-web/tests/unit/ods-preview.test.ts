import { expect, it, vi } from 'vitest'
it('Mock 只填起日或止日时按开放区间相交，未声明日期只在无日期筛选时显示', async () => {
  const controller = new AbortController()
  vi.stubGlobal('location', { origin: 'http://127.0.0.1:5178' })
  try {
    const { create, mockRead } = await import('@/api/ods/preview')
    for (const [i, dates] of [
      { data_start_date: '2026-12-01' },
      { data_end_date: '2026-12-01' },
      {},
    ].entries()) {
      const file = new File([String(i)], 'sample.xlsx')
      await create(
        { institution_id: '101', batch_name: '单端' + i, files: [file], ...dates },
        String(i),
        { csrf: 'test', signal: controller.signal, lifetime: controller.signal },
      )
    }
    function query(start = '', end = '') {
      const url = new URL('http://127.0.0.1:5178/api/v1/ods/import-batches')
      url.searchParams.set('batch_name', '单端')
      if (start) url.searchParams.set('data_start_date', start)
      if (end) url.searchParams.set('data_end_date', end)
      return mockRead(url)
    }
    expect(query()).toMatchObject({ total: 3 })
    expect
      .soft(query('2026-12-01', '2026-12-03'))
      .toMatchObject({ total: 2, items: [{ batch_name: '单端1' }, { batch_name: '单端0' }] })
    expect.soft(query('2026-12-02')).toMatchObject({ total: 1, items: [{ batch_name: '单端0' }] })
    expect
      .soft(query('', '2026-11-30'))
      .toMatchObject({ total: 1, items: [{ batch_name: '单端1' }] })
  } finally {
    controller.abort()
    vi.unstubAllGlobals()
  }
})
