import { expect, test, prefix, success } from './ods-api'
import { mockRead } from '../../src/api/ods/sample'
import type { Schema } from '../../src/api/ods/validate'
import { failure, checkStorage } from './auth-api'
import { exampleId } from '../../src/api/ods/sample'

test('数据中心进入，批次筛选按日期转换，检查详情、字典和原始宽表', async ({
  page,
  reads,
}, info) => {
  await page.goto('/health')
  await page.getByRole('button', { name: '数据中心' }).click()
  await page.getByRole('link', { name: '原始数据管理' }).click()
  await expect(page).toHaveURL('/ods')
  const button = (name: string) => page.getByRole('button', { name, exact: true })
  await expect(button('十二月随访汇总')).toBeVisible()
  await expect(page.getByText('另有 1 条质量提示')).toBeVisible()
  await page.screenshot({ path: info.outputPath('overview.png'), fullPage: true })
  await page.getByLabel('批次名称').fill('随访')
  await button('高级筛选').click()
  await page.getByLabel('上传起日').fill('2026-12-18')
  await page.getByLabel('上传止日').fill('2026-12-18')
  await button('查询').click()
  await expect(button('门诊记录增量')).toHaveCount(0)
  await expect(button('十二月随访汇总')).toBeVisible()
  const query = reads.filter((r) => r.pathname === prefix + '/import-batches').at(-1)!.searchParams
  expect(query.get('created_at_start')).toBe('2026-12-18T00:00:00+08:00')
  expect(query.get('created_at_end')).toBe('2026-12-18T16:00:00.000Z')
  await button('十二月随访汇总').click()
  await expect(page).toHaveURL('/ods?batch=' + exampleId)
  await button('文件详情').first().click()
  await expect(page.getByText('工作表与数据域')).toBeVisible()
  await button('字段字典').click()
  await expect(page.getByRole('columnheader', { name: '字典行号' })).toBeVisible()
  await button('原始数据').click()
  await button('浏览').first().click()
  const grid = page.getByLabel('原始记录', { exact: true })
  await expect(grid.getByText('评估', { exact: true })).toHaveAttribute('colspan', '3')
  await expect(grid.getByText('0000103')).toBeVisible()
  await expect(grid.getByText('空值', { exact: true })).toBeVisible()
  await expect(grid.getByText('空字符串')).toBeVisible()
  await button('查看第 3 行第 8 列原文').click()
  await expect(page.getByRole('dialog')).toContainText('下次联系时间')
  await button('关闭').last().click()
  await button('选列 8 / 8').click()
  await button('清空').click()
  await page.getByLabel(/列 7 评分/).check()
  await page.getByLabel(/列 5 评分/).check()
  await button('应用选列').click()
  await expect(grid.getByText('评估', { exact: true })).toHaveAttribute('colspan', '2')
  expect(reads.at(-1)?.searchParams.getAll('column_nos')).toEqual(['5', '7'])
  await expect(grid.locator('tbody tr').first().locator('td')).toHaveText(['3.20', '4.80'])
  await button('下一页').click()
  await expect(grid.getByRole('rowheader', { name: '23', exact: true })).toBeVisible()
  expect(reads.at(-1)?.searchParams.get('cursor')).toBe('sample-23')
  expect(reads.at(-1)?.searchParams.has('start_row')).toBe(false)
  await button('上一页').click()
  await expect(grid.getByRole('rowheader', { name: '3', exact: true })).toBeVisible()
  await checkStorage(page, '0000103', '下次联系时间', '十二月随访汇总')
})
test('异常详情和定位，缺行不高亮邻行，游标冲突重新查询', async ({ page }, info) => {
  await page.goto('/ods?tab=issues')
  const button = (name: string) => page.getByRole('button', { name, exact: true })
  await button('详情').first().click()
  await expect(page.getByRole('dialog')).toContainText('A4')
  await button('查看工作表').click()
  await expect(page.locator('.hit')).toHaveText('空值')
  await page.reload()
  await expect(page.locator('.hit')).toHaveText('空值')
  await page.screenshot({ path: info.outputPath('raw.png'), fullPage: true })
  await button('返回导入异常').click()
  await button('定位原行').nth(1).click()
  await expect(page.getByText(/第 28 行未返回原始记录/)).toContainText('第 29 行')
  await expect(page.locator('.located')).toHaveCount(0)
  await page.route('**/sheets/41/records?*', (r) => failure(r, 409, 'CURSOR_EXPIRED'), { times: 1 })
  await button('下一页').click()
  await expect(page.getByRole('alert')).toContainText('数据版本已变化')
  await button('重新查询').click()
  await expect(page.getByRole('rowheader', { name: '3', exact: true })).toBeVisible()
})
test('匿名守卫，未就绪不回退，空结果和超时分开提示', async ({ page, api }) => {
  api.signedIn = false
  await page.goto('/ods')
  await expect(page).toHaveURL('/login')
  api.signedIn = true
  await page.route('**/ods/summary', (r) => failure(r, 503, 'ODS_NOT_READY'), { times: 1 })
  await page.goto('/ods')
  await expect(page.getByRole('alert')).toContainText('原始数据服务尚未就绪')
  await expect(page.getByText('private-server-detail')).toHaveCount(0)
  await page.getByRole('button', { name: '重试' }).click()
  await expect(page.getByText('另有 1 条质量提示')).toBeVisible()
  await page.getByLabel('批次名称').fill('无结果')
  await page.getByRole('button', { name: '查询' }).click()
  await expect(page.getByText(/没有匹配的导入批次/)).toBeVisible()
  await page.route('**/ods/import-batches?*', (r) => r.abort('timedout'), { times: 1 })
  await page.getByRole('button', { name: '重置' }).click()
  await expect(page.getByRole('alert')).toContainText('请求超时')
  await expect(page.getByText('暂无导入批次')).toHaveCount(0)
})
test('未知总数只显示已处理行数，窄屏与暗色主题不溢出', async ({ page }, info) => {
  await page.goto('/ods?batch=22&file=33')
  await page.getByRole('button', { name: '查看进度' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('已处理 80 行')
  await expect(dialog).not.toContainText('%')
  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
  await page.getByRole('button', { name: '切换到暗色主题' }).click()
  for (const width of [1440, 1024, 800, 390, 320]) {
    await page.setViewportSize({ width, height: 800 })
    await expect(page.getByRole('heading', { name: '门诊记录.xlsx' })).toBeVisible()
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(width)
    if (width === 390)
      await page.screenshot({ path: info.outputPath('dark-mobile.png'), fullPage: true })
  }
})
test('同文件后退改看另一张表再前进，按历史目标重建行列和游标', async ({ page, reads }) => {
  const button = (name: string) => page.getByRole('button', { name, exact: true })
  await page.goto('/ods?batch=' + exampleId + '&file=31&view=issues')
  await button('定位原行').first().click()
  await expect(page.locator('.hit')).toHaveText('空值')
  await page.goBack()
  await expect(button('定位原行').first()).toBeVisible()
  await button('原始数据').click()
  await button('浏览').nth(1).click()
  await expect(page.getByText(/事件登记明细/).first()).toBeVisible()
  await expect(page.getByRole('rowheader', { name: '3', exact: true })).toBeVisible()
  const start = reads.length
  await page.goForward()
  await expect(page).toHaveURL(/sheet=41.*row=4/)
  await expect(page.locator('.hit')).toHaveText('空值')
  expect(
    reads
      .slice(start)
      .some(
        (u) =>
          u.pathname === prefix + '/sheets/41/records' &&
          u.searchParams.get('start_row') === '4' &&
          !u.searchParams.has('cursor'),
      ),
  ).toBe(true)
})

test('工作表详情暂无表头，按记录响应的 40 列表头分组、搜索和定位', async ({ page, reads }) => {
  const headers = [
    Array.from({ length: 40 }, (_, i) => (i ? null : '样例类别')),
    Array.from({ length: 40 }, (_, i) => '样例字段' + (i + 1)),
  ]
  await page.route('**/sheets/41', (r) =>
    success(r, { ...mockRead(new URL(r.request().url())), headers: null, header_merges: null }),
  )
  await page.route('**/sheets/41/records?*', async (r) => {
    const u = new URL(r.request().url())
    reads.push(u)
    const wanted = u.searchParams.getAll('column_nos').map(Number)
    const columns = Array.from({ length: 40 }, (_, i) => ({
      column_no: i + 1,
      category: '样例类别',
      field_name: '样例字段' + (i + 1),
    })).filter((c) => !wanted.length || wanted.includes(c.column_no))
    await success(r, {
      sheet_id: '41',
      sheet_name: '记录明细',
      data_domain: '来源记录明细',
      headers,
      header_merges: ['A1:AN1'],
      columns,
      items: [{ row_no: 4, id: '44', raw_data: columns.map((c) => '原值' + c.column_no) }],
      next_cursor: null,
    } satisfies Schema['RecordPage'])
  })
  await page.goto('/ods?batch=' + exampleId + '&file=31&view=raw&sheet=41&row=4&col=37')
  await expect(page.getByText('切换工作表')).toBeVisible()
  await expect(page.getByRole('button', { name: '选列 8 / 40' })).toBeVisible()
  await expect(page.locator('.hit')).toHaveText('原值37')
  expect(
    reads
      .filter((u) => u.pathname.endsWith('/records'))
      .at(-1)
      ?.searchParams.getAll('column_nos'),
  ).toEqual(['33', '34', '35', '36', '37', '38', '39', '40'])
  await page.getByRole('button', { name: '上一组列' }).click()
  await page.getByRole('button', { name: '选列 32 / 40' }).click()
  await page.getByRole('button', { name: '清空' }).click()
  await page.getByLabel('搜索列号或字段名').fill('样例字段37')
  await page.getByLabel(/列 37 样例字段37/).check()
  await page.getByRole('button', { name: '应用选列' }).click()
  await expect(page.locator('.hit')).toHaveText('原值37')
  await expect(page.getByRole('button', { name: '选列 1 / 40' })).toBeVisible()
})

test('ODS_CURSOR_EXPIRED 自动回首页，丢弃旧定位、游标栈，保留非连续选列', async ({ page }) => {
  const requests: URL[] = []
  let expired = false
  await page.route('**/sheets/41/records?*', (r) => {
    const u = new URL(r.request().url())
    requests.push(u)
    if (u.searchParams.has('cursor') && !expired) {
      expired = true
      return failure(r, 409, 'ODS_CURSOR_EXPIRED')
    }
    return r.fallback()
  })
  await page.goto('/ods?batch=' + exampleId + '&file=31&view=raw&sheet=41&row=28&col=5')
  await expect(page.getByText(/第 28 行未返回原始记录/)).toBeVisible()
  const button = (name: string) => page.getByRole('button', { name, exact: true })
  await button('选列 8 / 8').click()
  await button('清空').click()
  await page.getByLabel(/列 7 评分/).check()
  await page.getByLabel(/列 5 评分/).check()
  await button('应用选列').click()
  const grid = page.getByLabel('原始记录', { exact: true })
  await expect(grid.locator('tbody tr').first().locator('td')).toHaveCount(2)
  await button('下一页').click()
  await expect.poll(() => expired).toBe(true)
  await expect(grid.getByRole('rowheader', { name: '3', exact: true })).toBeVisible()
  await expect(page.locator('main')).toContainText(/第一页|首页/)
  await expect(button('上一页')).toBeDisabled()
  await expect(page.locator('.located')).toHaveCount(0)
  const last = requests.at(-1)!.searchParams
  expect(last.has('cursor')).toBe(false)
  expect(last.has('start_row')).toBe(false)
  expect(last.getAll('column_nos')).toEqual(['5', '7'])
  expect(requests.filter((u) => u.searchParams.has('cursor'))).toHaveLength(1)
})

test('首页也拒绝时停止自动重查，避免游标失效循环', async ({ page }) => {
  await page.goto('/ods?file=31&view=raw&sheet=41')
  const grid = page.getByLabel('原始记录', { exact: true })
  await expect(grid.getByRole('rowheader', { name: '3', exact: true })).toBeVisible()
  const requests: URL[] = []
  await page.route('**/sheets/41/records?*', (r) => {
    requests.push(new URL(r.request().url()))
    return failure(r, 409, 'ODS_CURSOR_EXPIRED')
  })
  await page.getByRole('button', { name: '下一页', exact: true }).click()
  await expect.poll(() => requests.length).toBe(2)
  await expect(page.getByRole('alert').getByRole('button', { name: /重试|重新查询/ })).toBeVisible()
  expect(requests.map((r) => r.searchParams.has('cursor'))).toEqual([true, false])
})
