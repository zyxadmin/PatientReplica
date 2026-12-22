import type { Locator, Page, Request } from '@playwright/test'
import type { Schema } from '../../src/api/ods/validate'
import { expect, success } from './ods-api'
import { checkStorage, failure } from './auth-api'
import {
  detail,
  file,
  fileUrl as traceUrl,
  ok,
  other,
  patient,
  records,
  stats,
  summary,
  test,
} from './ods-patient-api'
import sample from './ods-patient-sample'
import { exampleId, mockRead } from '../../src/api/ods/sample'

const fileUrl = '/ods?batch=' + exampleId + '&file=31'
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const field = (page: Page) => page.getByRole('textbox', { name: '脱敏患者编号', exact: true })
const grid = (page: Page) => page.getByLabel('原始记录', { exact: true })
const row = (page: Page, name: string) =>
  page
    .getByRole('row')
    .filter({ hasText: name })
    .filter({ has: button(page, '浏览') })
const browse = (page: Page, name = '门诊记录') =>
  row(page, name).getByRole('button', { name: '浏览' })
const back = (page: Page) => button(page, '返回患者查询结果')

async function query(page: Page, number = patient) {
  await expect(field(page)).toBeVisible()
  await field(page).fill(number)
  await button(page, '查询').click()
}

async function openTrace(page: Page) {
  await page.goto(fileUrl)
  await expect(page.getByRole('heading', { name: '随访记录_12.xlsx' })).toBeVisible()
  const trace = button(page, '患者追溯')
  await expect(trace).toBeVisible()
  await trace.click()
  const input = page.getByRole('textbox', { name: '脱敏患者编号', exact: true })
  await expect(input).toBeVisible()
  return input
}

test('保留异常来源、原行定位、原有四个标签及返回入口', async ({ page }) => {
  const leaked: string[] = []
  page.on('request', (r) => {
    if (Object.keys(r.headers()).some((k) => k.startsWith('x-ods-')))
      leaked.push('普通请求携带患者头')
  })
  await page.goto(fileUrl + '&tab=issues&view=raw&sheet=41&row=4&col=1')
  await expect(page.locator('.hit')).toHaveText('空值')
  await button(page, '字段字典').click()
  await expect(page.getByRole('columnheader', { name: '字典行号' })).toBeVisible()
  await button(page, '导入异常').click()
  await expect(page.getByRole('form', { name: '异常筛选' })).toBeVisible()
  await button(page, '文件详情').click()
  await expect(page.getByRole('heading', { name: '工作表与数据域' })).toBeVisible()
  await button(page, '原始数据').click()
  await expect(button(page, '浏览').first()).toBeVisible()
  await button(page, '返回导入异常').click()
  await expect(page).toHaveURL('/ods?tab=issues')
  expect(leaked).toEqual([])
})

test('患者追溯仅在文件详情的导入异常右侧出现，切入时清除普通原行定位', async ({ page }) => {
  await page.goto('/ods')
  const trace = button(page, '患者追溯')
  await expect(button(page, '十二月随访汇总')).toBeVisible()
  await expect(trace).toHaveCount(0)
  await button(page, '十二月随访汇总').click()
  await expect(button(page, '文件详情').first()).toBeVisible()
  await expect(trace).toHaveCount(0)
  await button(page, '文件详情').first().click()
  await expect(page.getByRole('heading', { name: '随访记录_12.xlsx' })).toBeVisible()
  await expect(page.locator('.ods .tabs:visible button')).toHaveText([
    '文件详情',
    '原始数据',
    '字段字典',
    '导入异常',
    '患者追溯',
  ])
  await page.goto(fileUrl + '&tab=issues&view=raw&sheet=41&row=4&col=1')
  await expect(page.locator('.hit')).toBeVisible()
  await trace.click()
  await expect(trace).toHaveAttribute('aria-pressed', 'true')
  const query = new URL(page.url()).searchParams
  expect(Object.fromEntries(query)).toEqual({
    batch: exampleId,
    file: '31',
    tab: 'issues',
    view: 'patient',
  })
  await expect(page.getByLabel('原始记录', { exact: true })).toHaveCount(0)
  await button(page, '返回导入异常').click()
  await expect(page).toHaveURL('/ods?tab=issues')
})

test('未查询仅显示编号条件，空白不能提交，重置和重新进入均清除草稿', async ({ page }) => {
  const input = await openTrace(page)
  await expect(input).toHaveAttribute('placeholder', '请输入脱敏患者编号')
  await expect(page.getByRole('textbox')).toHaveCount(1)
  await expect(page.getByRole('combobox')).toHaveCount(0)
  await expect(button(page, '浏览')).toHaveCount(0)
  const submit = button(page, '查询')
  const reset = button(page, '重置')
  await expect(submit).toBeVisible()
  await expect(reset).toBeVisible()
  const requests: string[] = []
  await page.route('**/api/**', (route) => {
    requests.push(route.request().method())
    return route.abort()
  })
  for (const value of ['', '   ']) {
    await input.fill(value)
    await input.press('Enter')
    if (await submit.isEnabled()) await submit.click()
  }
  await input.fill(patient)
  await reset.click()
  await expect(input).toHaveValue('')
  await input.fill(patient)
  await checkStorage(page, patient)
  expect(requests).toEqual([])
  await page.unroute('**/api/**')
  await button(page, '字段字典').click()
  await expect(page.getByRole('columnheader', { name: '字典行号' })).toBeVisible()
  await button(page, '患者追溯').click()
  await expect(input).toHaveValue('')
  await checkStorage(page, patient)
})

for (const action of ['点击查询', '按 Enter']) {
  test(action + '触发单次查询，断网保留输入并保护编号', async ({ page, wire }) => {
    await page.goto(traceUrl)
    const input = field(page)
    await expect(input).toBeVisible()
    const leaks: string[] = []
    page.on('console', (msg) => {
      if (msg.text().includes(patient)) leaks.push('控制台')
    })
    page.on('framenavigated', (frame) => {
      if (frame.url().includes(patient)) leaks.push('导航')
    })
    wire.push(stats(patient, (route) => route.abort('internetdisconnected')))
    await input.fill(patient)
    if (action === '点击查询') await button(page, '查询').click()
    else await input.press('Enter')
    await expect(page.getByRole('alert')).toContainText(/连接失败|网络|请求失败/)
    await expect(input).toHaveValue(patient)
    await expect(button(page, '浏览')).toHaveCount(0)
    await checkStorage(page, patient)
    await button(page, '重置').click()
    await expect(input).toHaveValue('')
    await expect(page.getByRole('alert')).toHaveCount(0)
    expect(leaks).toEqual([])
  })
}

const plans = [
  { number: patient, total: 10, lines: [[13, 191], [32, 33, 34, 571, 572], [7], [7, 103]] },
  {
    number: other,
    total: 17,
    lines: [
      [414, 526, 740],
      [1244, 1245, 1246, 1571, 1572, 1573, 2209, 2210, 2211],
      [160, 293],
      [253, 312, 432],
    ],
  },
]
const totalText = (total: number) =>
  new RegExp('共\\s*4\\s*个数据域[，,、\\s]+' + total + '\\s*条原始记录')
const traceTable = (page: Page) =>
  page.getByRole('table').filter({ has: page.getByRole('columnheader', { name: '患者记录数' }) })
const excelText = (value: string | null) =>
  value === null ? '空值' : value === '' ? '空字符串' : value

async function checkCells(page: Page, s: (typeof sample)[number], expected: typeof s.records) {
  let positions = 0
  const raw = grid(page)
  await expect(raw.locator('thead tr:first-child th')).toHaveText(['原行号', ...new Set(s.groups)])
  await expect(raw.locator('thead tr:last-child th')).toHaveText(
    s.headers.map((h, j) => new RegExp('^' + h + '\\s*列\\s*' + (j + 1) + '$')),
  )
  await expect(raw.locator('tbody tr')).toHaveCount(expected.length)
  for (const [index, r] of expected.entries()) {
    const actual = raw.locator('tbody tr').nth(index)
    await expect(actual.locator('th')).toHaveText(String(r.line))
    expect(await actual.locator('td').allTextContents()).toEqual(r.values.map(excelText))
    positions += r.values.length
  }
  return positions
}

// 借现有普通浏览入口独立检验 DOM 断言，不依赖尚未实现的患者标签。
test('普通 RawGrid 使用同一组逐格断言验证虚构样本表头及原始文本', async ({ page }) => {
  const raw = records()
  await page.route('**/ods/sheets/41', (route) =>
    success(route, {
      ...mockRead(new URL('http://127.0.0.1:5178/api/v1/ods/sheets/41')),
      sheet_name: raw.sheet_name,
      data_domain: raw.data_domain,
      headers: raw.headers,
      header_merges: raw.header_merges,
    }),
  )
  await page.route('**/ods/sheets/41/records?*', (route) =>
    success(route, { ...raw, sheet_id: '41' }),
  )
  await page.goto(fileUrl + '&view=raw&sheet=41')
  const s = sample[0]!
  expect(
    await checkCells(
      page,
      s,
      s.records.filter((r) => r.values[0] === patient),
    ),
  ).toBe(28)
})
test('指定两名虚构患者：按表核对 27 行及 284 个原始字段，返回不重查', async ({ page, wire }) => {
  const secrets = [
    patient,
    other,
    'MZ2601080011',
    Buffer.from(patient).toString('base64url'),
    Buffer.from(other).toString('base64url'),
  ]
  const leaked: string[] = []
  const check = (value: string, source: string) => {
    if (secrets.some((s) => value.includes(s))) leaked.push(source)
  }
  page.on('console', (m) => check(m.text(), 'console'))
  page.on('request', (r) => check(decodeURIComponent(r.url()), 'URL'))
  page.on('framenavigated', (f) => check(f.url(), '导航'))
  await page.goto(traceUrl)
  await expect(field(page)).toBeVisible()
  let positions = 0
  for (const { number, total, lines } of plans) {
    const version = number === patient ? 'round1' : 'round2'
    wire.push(stats(number, ok(summary(number, version))))
    await query(page, number)
    await expect(page.getByText(new RegExp('患者编号\\s*' + number))).toBeVisible()
    await expect(page.getByText(totalText(total))).toBeVisible()
    const table = traceTable(page)
    await expect(table.getByRole('columnheader')).toHaveText([
      '工作表',
      '数据域',
      '患者记录数',
      '操作',
    ])
    await expect(table.locator('tbody tr')).toHaveCount(4)
    for (const [i, s] of sample.entries()) {
      const expected = s.records.filter((r) => r.values[0] === number)
      expect(expected.map((r) => r.line)).toEqual(lines[i])
      await expect(table.locator('tbody tr').nth(i).locator('td')).toHaveText([
        i + 2 + ' · ' + s.name,
        s.domain,
        String(lines[i]!.length),
        '浏览',
      ])
      wire.push(detail(number, String(37 + i), version + '.' + i, ok(records(i, number))))
      await browse(page, s.name).click()
      positions += await checkCells(page, s, expected)
      await expect(button(page, '下一页')).toBeDisabled()
      await expect(button(page, '定位行')).toHaveCount(0)
      await checkStorage(page, ...secrets)
      await back(page).click()
      await expect(field(page)).toHaveValue(number)
      await expect(page.getByText(totalText(total))).toBeVisible()
      await expect(grid(page)).toHaveCount(0)
    }
  }
  expect(positions).toBe(284)
  await button(page, '重置').click()
  await expect(traceTable(page)).toHaveCount(0)
  await expect(field(page)).toHaveValue('')
  await checkStorage(page, ...secrets)
  expect(leaked).toEqual([])
})

const noMatch = /无匹配|未匹配|未找到|未查询到|没有匹配|没有该患者/
test('保留前导零、大小写、有效空格及非 ASCII 字节；完整零匹配仍列出各表', async ({
  page,
  wire,
}) => {
  const number = ' 00aZ患者😀? '
  await page.goto(traceUrl)
  wire.push(stats(number, ok(summary(number))))
  await query(page, number)
  await expect(page.getByText(noMatch)).toBeVisible()
  await expect(traceTable(page).locator('tbody tr')).toHaveCount(4)
  for (const s of sample) {
    await expect(row(page, s.name).locator('td').nth(2)).toHaveText('0')
    await expect(browse(page, s.name)).toBeDisabled()
  }
  await checkStorage(page, number, Buffer.from(number).toString('base64url'))
})

test('部分统计与作废历史同时呈现，区分零、未知域与四种不可查原因', async ({ page, wire }) => {
  const empty = summary(other + 'x').patient_trace.sheets[0]!
  const reasons = [
    '缺少脱敏患者编号列',
    '脱敏患者编号列重复',
    '工作表结构异常，请查看导入异常',
    '工作表扫描未完成，请查看导入异常',
  ]
  const sheets = reasons.map((reason, i) => ({
    ...empty,
    sheet_id: String(102 + i),
    sheet_no: i + 3,
    sheet_name: '异常表' + i,
    data_domain: i === 3 ? null : '门诊诊疗',
    queryable: false,
    reason,
    matched_count: null,
  }))
  const warning = '文件导入尚未完成或存在失败，仅统计已保存的记录'
  const response = {
    ...file,
    status: 3,
    scan_complete: false,
    sheet_count: 6,
    voided_at: file.updated_at,
    voided_by: '测试管理员',
    void_reason: '历史复核',
    patient_trace: {
      sheets: [empty, ...sheets],
      matched_total: 0,
      complete: false,
      warnings: [warning],
      domains: [{ data_domain: '门诊诊疗', matched_count: 0, complete: false }],
    },
  }
  await page.route(
    '**/ods/files/17',
    (route) => success(route, { ...response, patient_trace: undefined }),
    { times: 1 },
  )
  await page.goto(traceUrl)
  await expect(page.getByText('已作废', { exact: true }).first()).toBeVisible()
  wire.push(stats(patient, ok(response)))
  await query(page)
  await expect(page.getByText(warning, { exact: false })).toBeVisible()
  await expect(page.getByText(/门诊诊疗.*(不完整|部分|未完成)/)).toBeVisible()
  await expect(page.getByText(/仅.*已保存.*可查询.*记录/)).toBeVisible()
  await expect(page.getByText(noMatch)).toHaveCount(0)
  await expect(row(page, '门诊记录').locator('td').nth(2)).toHaveText('0')
  for (const s of sheets) {
    const tr = row(page, s.sheet_name)
    await expect(tr).toContainText(s.reason)
    await expect(tr.locator('td').nth(2)).not.toContainText('0')
    await expect(browse(page, s.sheet_name)).toBeDisabled()
  }
  await expect(row(page, '异常表3').locator('td').nth(1)).not.toContainText('门诊诊疗')
})

test('同域两表按域合计，按工作表选择，不串用首游标和表头', async ({ page, wire }) => {
  const source = summary().patient_trace
  const sheets = source.sheets.map((s, i) => (i < 2 ? { ...s, data_domain: '同一业务域' } : s))
  const trace = {
    ...source,
    sheets,
    domains: [
      { data_domain: '同一业务域', matched_count: 7, complete: true },
      ...source.domains.slice(2),
    ],
  }
  await page.goto(traceUrl)
  wire.push(stats(patient, ok({ ...file, patient_trace: trace })))
  await query(page)
  await expect(page.getByText(/共\s*3\s*个数据域.*10\s*条原始记录/)).toBeVisible()
  await expect(page.getByText(/同一业务域[：:·\s]*7\s*条/)).toBeVisible()
  await expect(traceTable(page).locator('tbody tr')).toHaveCount(4)
  for (const i of [1, 0]) {
    const s = sheets[i]!
    wire.push(
      detail(patient, s.sheet_id, 'first.' + i, ok({ ...records(i), data_domain: s.data_domain })),
    )
    await browse(page, s.sheet_name).click()
    await expect(grid(page).locator('tbody th')).toHaveText(plans[0]!.lines[i]!.map(String))
    await back(page).click()
  }
})

test('分页只用患者游标；选列回到首游标，区分同名列、空值与空串，长文本可展开', async ({
  page,
  wire,
}) => {
  const info = summary()
  info.patient_trace.sheets[0]!.matched_count = 21
  info.patient_trace.domains[0]!.matched_count = 21
  info.patient_trace.matched_total = 29
  const raw = records()
  const long = '虚构的长文本，核对完整内容。'.repeat(15)
  raw.headers[1] = [...raw.headers[1]!]
  raw.headers[1][3] = '主诉'
  raw.columns[3]!.field_name = '主诉'
  const base = raw.items[0]!
  const first = {
    ...raw,
    next_cursor: 'next.abc_DEF-7',
    items: Array.from({ length: 20 }, (_, j) => {
      const values = [...base.raw_data]
      values[3] = j === 0 ? null : ''
      values[8] = long
      return { id: String(401 + j), row_no: 13 + 2 * j, raw_data: values }
    }),
  }
  const last = { ...raw, items: [raw.items[1]!] }
  const projection = {
    ...first,
    columns: [raw.columns[3]!, raw.columns[8]!],
    items: first.items.map((r) => ({ ...r, raw_data: [r.raw_data[3], r.raw_data[8]] })),
    next_cursor: 'projected.next',
  }
  await page.goto(traceUrl)
  wire.push(stats(patient, ok(info)), detail(patient, '37', 'first.0', ok(first)))
  await query(page)
  await browse(page).click()
  const rawGrid = grid(page)
  await expect(rawGrid.locator('tbody tr')).toHaveCount(20)
  await button(page, '查看第 13 行第 9 列原文').click()
  await expect(page.getByRole('dialog')).toContainText(long)
  await button(page, '关闭').last().click()
  await checkStorage(page, long, patient)
  wire.push(detail(patient, '37', 'next.abc_DEF-7', ok(last)))
  await button(page, '下一页').click()
  await expect(rawGrid.locator('tbody th')).toHaveText(['191'])
  await expect(button(page, '下一页')).toBeDisabled()
  wire.push(detail(patient, '37', 'first.0', ok(projection), [4, 9]))
  await button(page, '选列 14 / 14').click()
  await button(page, '清空').click()
  await page.getByLabel('列 9 主诉', { exact: true }).check()
  await page.getByLabel('列 4 主诉', { exact: true }).check()
  await button(page, '应用选列').click()
  await expect(rawGrid.locator('tbody tr').first().locator('td')).toHaveText(['空值', long])
  await expect(rawGrid.locator('tbody tr').nth(1).locator('td')).toHaveText(['空字符串', long])
  await expect(rawGrid.locator('thead tr:first-child th')).toHaveText([
    '原行号',
    '接诊信息',
    '门诊病历',
  ])
  const projectedLast = {
    ...last,
    columns: projection.columns,
    items: last.items.map((r) => ({ ...r, raw_data: [r.raw_data[3], r.raw_data[8]] })),
  }
  wire.push(detail(patient, '37', 'projected.next', ok(projectedLast), [4, 9]))
  await button(page, '下一页').click()
  await expect(rawGrid.locator('tbody th')).toHaveText(['191'])
  wire.push(detail(patient, '37', 'first.0', ok(projection), [4, 9]))
  await button(page, '上一页').click()
  await expect(rawGrid.locator('tbody th').first()).toHaveText('13')
})

test('游标过期必须重新统计并读取新首游标，返回列表显示新数量', async ({ page, wire }) => {
  const updated = summary(patient, 'fresh')
  updated.patient_trace.matched_total = 9
  updated.patient_trace.sheets[0]!.matched_count = 1
  updated.patient_trace.domains[0]!.matched_count = 1
  const raw = records()
  await page.goto(traceUrl)
  wire.push(
    stats(patient, ok(summary())),
    detail(patient, '37', 'first.0', (r) => failure(r, 409, 'ODS_CURSOR_EXPIRED')),
    stats(patient, ok(updated)),
    detail(patient, '37', 'fresh.0', ok({ ...raw, items: [raw.items[1]] })),
  )
  await query(page)
  await browse(page).click()
  await expect(grid(page).locator('tbody th')).toHaveText(['191'])
  await back(page).click()
  await expect(row(page, '门诊记录').locator('td').nth(2)).toHaveText('1')
  await expect(page.getByText(totalText(9))).toBeVisible()
})

const errorCases = [
  [403, 'AUTH_FORBIDDEN', /无权|权限/],
  [404, 'ODS_NOT_FOUND', /不存在|不可用|未找到/],
  [422, 'COMMON_VALIDATION_ERROR', /无效|检查|条件/],
  [503, 'ODS_UNAVAILABLE', /暂不可用|暂时无法|未就绪|稍后/],
] as const
for (const [status, code, message] of errorCases) {
  test('明细 ' + status + ' 明确报错且不回退到普通记录', async ({ page, wire }) => {
    await page.goto(traceUrl)
    wire.push(
      stats(patient, ok(summary())),
      detail(patient, '37', 'first.0', (r) => failure(r, status, code)),
    )
    await query(page)
    await browse(page).click()
    await expect(page.getByRole('alert')).toContainText(message)
    await expect(grid(page)).toHaveCount(0)
    await expect(page.getByText('private-server-detail')).toHaveCount(0)
  })
}

test('会话过期退出患者明细与统计，不将编号带入登录跳转', async ({ page, wire }) => {
  await page.goto(traceUrl)
  wire.push(
    stats(patient, ok(summary())),
    detail(patient, '37', 'first.0', (r) => failure(r, 401, 'AUTH_UNAUTHORIZED')),
  )
  await query(page)
  await browse(page).click()
  await expect(page).toHaveURL('/login')
  await expect(page.getByText(patient, { exact: false })).toHaveCount(0)
  await checkStorage(page, patient)
})

test('统计拒绝旧版普通详情、错文件、错批次、无效统计与权限错误，均不得渲染为零', async ({
  page,
  wire,
}) => {
  await page.goto(traceUrl)
  const valid = summary()
  const invalid = [
    file,
    { ...valid, patient_trace: null },
    { ...valid, id: '18' },
    { ...valid, batch_id: '16' },
    { ...valid, patient_trace: { ...valid.patient_trace, matched_total: '10' } },
  ]
  for (const [i, data] of invalid.entries()) {
    wire.push(stats(patient, ok(data)))
    await query(page)
    await expect(page.getByRole('alert'), '无效响应 ' + i).toBeVisible()
    await expect(traceTable(page)).toHaveCount(0)
    await expect(button(page, '浏览')).toHaveCount(0)
    await button(page, '重置').click()
    await expect(page.getByRole('alert')).toHaveCount(0)
  }
  wire.push(stats(patient, (r) => failure(r, 403, 'AUTH_FORBIDDEN')))
  await query(page)
  await expect(page.getByRole('alert')).toContainText(/权限|无权/)
  await expect(traceTable(page)).toHaveCount(0)
})

test('工作表归属不符时禁止渲染其他表的原始记录', async ({ page, wire }) => {
  await page.goto(traceUrl)
  wire.push(stats(patient, ok(summary())), detail(patient, '37', 'first.0', ok(records(1, other))))
  await query(page)
  await browse(page).click()
  await expect(page.getByRole('alert')).toBeVisible()
  await expect(grid(page)).toHaveCount(0)
  await expect(page.getByText(other, { exact: false })).toHaveCount(0)
})

// 在放行夹具前等待同一请求被操作取消。3 秒上限排除 Axios 的 10 秒超时。
async function cancelHeld(page: Page, request: Request, action: Locator) {
  expect(request.failure()).toBeNull()
  const [failed] = await Promise.all([
    page.waitForEvent('requestfailed', { predicate: (r) => r === request, timeout: 3000 }),
    action.click(),
  ])
  expect(failed.failure()?.errorText).toBe('net::ERR_ABORTED')
}

test('重新查询时清空旧统计，旧明细请求在返回后取消，迟到内容不能进入新患者页面', async ({
  page,
  wire,
}) => {
  await page.goto(traceUrl)
  let release!: () => void
  const held = new Promise<void>((resolve) => {
    release = resolve
  })
  wire.push(
    stats(patient, ok(summary())),
    detail(patient, '37', 'first.0', async (route) => {
      await held
      await ok(records())(route)
    }),
  )
  await query(page)
  await expect(browse(page)).toBeEnabled()
  const started = page.waitForRequest((r) => r.url().includes('cursor=first.0'))
  try {
    await browse(page).click()
    await cancelHeld(page, await started, back(page))
    wire.push(stats(other, ok(summary(other, 'new'))))
    await query(page, other)
    await expect(row(page, '门诊记录').locator('td').nth(2)).toHaveText('3')
  } finally {
    release()
  }
  wire.push(detail(other, '37', 'new.0', ok(records(0, other))))
  await browse(page).click()
  await expect(grid(page).locator('tbody th')).toHaveText(['414', '526', '740'])
  await expect(grid(page)).not.toContainText(patient)
})

test('切换患者的在途统计可重置，取消后不显示旧结果，换文件后从空白开始', async ({ page, wire }) => {
  await page.goto(traceUrl)
  wire.push(stats(patient, ok(summary())))
  await query(page)
  await expect(browse(page)).toBeEnabled()
  let release!: () => void
  const held = new Promise<void>((resolve) => {
    release = resolve
  })
  wire.push(
    stats(other, async (route) => {
      await held
      await ok(summary(other))(route)
    }),
  )
  const started = page.waitForRequest(
    (r) => r.headers()['x-ods-patient-no'] === Buffer.from(other).toString('base64url'),
  )
  await query(page, other)
  const request = await started
  try {
    await expect(traceTable(page)).toHaveCount(0)
    await expect(page.getByText(patient, { exact: false })).toHaveCount(0)
    await expect(page.getByText(/正在查询|正在加载|查询中/).first()).toBeVisible()
    await cancelHeld(page, request, button(page, '重置'))
  } finally {
    release()
  }
  await expect(field(page)).toHaveValue('')
  await expect(traceTable(page)).toHaveCount(0)
  await expect(page.getByRole('alert')).toHaveCount(0)
  wire.push(stats(patient, ok(summary())))
  await query(page)
  await expect(browse(page)).toBeEnabled()
  // 同一个 SPA 中经批次进入第二个虚构文件，不能借助整页重载清空状态。
  const batch = mockRead(new URL('http://127.0.0.1:5178/api/v1/ods/import-batches/' + exampleId))
  const second = { ...file, id: '18', file_name: '另一个虚构文件.xlsx', file_hash: 'a'.repeat(64) }
  await page.route('**/ods/import-batches/15', (r) =>
    success(r, { ...batch, id: '15', institution_id: '3' }),
  )
  await page.route('**/ods/import-batches/15/files?*', (r) =>
    success(r, { items: [file, second], page: 1, page_size: 20, total: 2 }),
  )
  await page.route(
    '**/ods/files/18',
    (r) => {
      expect(r.request().headers()['x-ods-patient-no']).toBeUndefined()
      return success(r, second)
    },
    { times: 1 },
  )
  await button(page, '返回批次详情').click()
  await page
    .getByRole('row')
    .filter({ hasText: second.file_name })
    .getByRole('button', { name: '文件详情' })
    .click()
  await expect(page.getByRole('heading', { name: second.file_name })).toBeVisible()
  await button(page, '患者追溯').click()
  await expect(field(page)).toHaveValue('')
  await expect(traceTable(page)).toHaveCount(0)
  await checkStorage(page, patient, other)
})

test('有数量却缺失首游标时不能打开明细', async ({ page, wire }) => {
  const invalid = summary()
  invalid.patient_trace.sheets[0]!.first_cursor = null
  await page.goto(traceUrl)
  wire.push(stats(patient, ok(invalid)))
  await query(page)
  await expect(page.getByRole('alert').or(browse(page)).first()).toBeVisible()
  await expect(browse(page).and(page.locator(':enabled'))).toHaveCount(0)
  await expect(grid(page)).toHaveCount(0)
})

test('切换标签后普通原始浏览不得继承患者头和游标', async ({ page }) => {
  const input = await openTrace(page)
  const payload = summary()
  await page.route(
    '**/ods/files/31',
    async (route) => {
      expect(route.request().headers()['x-ods-patient-no']).toBe('U0lNLVAwMDExOQ')
      await success(route, { ...payload, id: '31', batch_id: exampleId })
    },
    { times: 1 },
  )
  await input.fill(patient)
  await button(page, '查询').click()
  await expect(browse(page)).toBeEnabled()
  await button(page, '原始数据').click()
  const original = page.waitForRequest((r) =>
    new URL(r.url()).pathname.endsWith('/sheets/41/records'),
  )
  await button(page, '浏览').first().click()
  const req = await original
  expect(req.headers()['x-ods-patient-no']).toBeUndefined()
  expect(req.headers()['x-ods-file-id']).toBeUndefined()
  expect(new URL(req.url()).searchParams.has('cursor')).toBe(false)
  await expect(grid(page).getByText('0000103')).toBeVisible()
  await button(page, '患者追溯').click()
  await expect(input).toHaveValue('')
  await expect(traceTable(page)).toHaveCount(0)
})

test('离线夹具自检：用交接示例头验证拦截及 8 页样本，不代表页面查询通过', async ({
  page,
  wire,
}) => {
  await page.goto(traceUrl)
  await expect(page.getByRole('heading', { name: file.file_name })).toBeVisible()
  let fields = 0
  for (const { number, total, lines } of plans) {
    wire.push(stats(number, ok(summary(number))))
    for (let i = 0; i < 4; i++)
      wire.push(detail(number, String(37 + i), 'first.' + i, ok(records(i, number))))
    const result = await page.evaluate(
      async (header) => {
        const headers = { 'X-ODS-Patient-No': header }
        const response = await fetch('/api/v1/ods/files/17', { headers })
        const trace = (await response.json()).data.patient_trace
        const pages = []
        for (const s of trace.sheets) {
          const res = await fetch(
            '/api/v1/ods/sheets/' + s.sheet_id + '/records?cursor=' + s.first_cursor + '&limit=20',
            {
              headers: { ...headers, 'X-ODS-File-Id': '17' },
            },
          )
          pages.push((await res.json()).data)
        }
        return { total: trace.matched_total, pages }
      },
      number === patient ? 'U0lNLVAwMDExOQ' : 'U0lNLVAwMDAwMQ',
    )
    expect(result.total).toBe(total)
    for (const [index, raw] of result.pages.entries()) {
      expect(raw).toEqual(records(index, number))
      expect(raw.items.map((r: { row_no: number }) => r.row_no)).toEqual(lines[index])
      for (const r of raw.items) {
        expect(r.raw_data[0]).toBe(number)
        expect(r.raw_data).toHaveLength(sample[index]!.headers.length)
        fields += r.raw_data.length
      }
    }
  }
  expect(fields).toBe(284)
})

test('患者宽表在续页跨过第 32 列后回首游标，往返列组保持原列和值', async ({ page, wire }) => {
  const info = summary()
  info.patient_trace.sheets[0]!.matched_count = 21
  info.patient_trace.domains[0]!.matched_count = 21
  info.patient_trace.matched_total = 29
  const names = Array.from({ length: 40 }, (_, i) =>
    i === 39 ? '脱敏患者编号' : '原字段' + (i + 1),
  )
  const headers = [names.map((_, i) => (i === 0 ? '跨组类别' : null)), names]
  const header_merges = ['A1:AN1']
  const left = Array.from({ length: 32 }, (_, i) => i + 1)
  const right = [33, 34, 35, 36, 37, 38, 39, 40]
  const value = (line: number, n: number) => (n === 40 ? patient : '行' + line + '列' + n)
  function projected(cols: number[], last = false): Schema['RecordPage'] {
    const lines = last ? [191] : Array.from({ length: 20 }, (_, i) => 13 + i)
    return {
      sheet_id: '37',
      sheet_name: '门诊记录',
      data_domain: '门诊诊疗',
      headers,
      header_merges,
      columns: cols.map((n) => ({
        column_no: n,
        category: '跨组类别',
        field_name: names[n - 1]!,
        dictionary_row_no: n + 1,
      })),
      items: lines.map((line) => ({
        id: String(4000 + line),
        row_no: line,
        raw_data: cols.map((n) => value(line, n)),
      })),
      next_cursor: last ? null : cols[0] === 1 ? 'left.next' : 'right.next',
    }
  }
  await page.route('**/ods/sheets/37', (route) => {
    expect(route.request().method()).toBe('GET')
    return success(route, {
      id: '37',
      file_id: '17',
      sheet_no: 2,
      sheet_name: '门诊记录',
      data_domain: '门诊诊疗',
      sheet_type: 'BUSINESS',
      header_row: 1,
      header_end_row: 2,
      data_start_row: 3,
      headers,
      header_merges,
      status: 2,
      scan_complete: true,
      total_rows: 1000,
      success_rows: 1000,
      failed_rows: 0,
    } satisfies Schema['SheetDetail'])
  })
  await page.goto(traceUrl)
  wire.push(stats(patient, ok(info)), detail(patient, '37', 'first.0', ok(projected(left)), left))
  await query(page)
  await browse(page).click()
  const raw = grid(page)
  const firstRow = raw.locator('tbody tr').first()
  const head = raw.locator('thead tr:last-child th')
  await expect(head).toHaveCount(32)
  await expect(firstRow.locator('td').last()).toHaveText('行13列32')
  wire.push(detail(patient, '37', 'left.next', ok(projected(left, true)), left))
  await button(page, '下一页').click()
  await expect(firstRow.locator('th')).toHaveText('191')
  wire.push(detail(patient, '37', 'first.0', ok(projected(right)), right))
  await button(page, '下一组列').click()
  await expect(head).toHaveCount(8)
  await expect(head.first()).toContainText('原字段33')
  await expect(head.last()).toContainText('脱敏患者编号')
  await expect(raw.getByRole('columnheader', { name: '跨组类别' })).toHaveAttribute('colspan', '8')
  await expect(firstRow.locator('th')).toHaveText('13')
  await expect(firstRow.locator('td')).toHaveText([
    '行13列33',
    '行13列34',
    '行13列35',
    '行13列36',
    '行13列37',
    '行13列38',
    '行13列39',
    patient,
  ])
  wire.push(detail(patient, '37', 'first.0', ok(projected(left)), left))
  await button(page, '上一组列').click()
  await expect(head).toHaveCount(32)
  await expect(firstRow.locator('td').first()).toHaveText('行13列1')
  await expect(firstRow.locator('td').last()).toHaveText('行13列32')
})
