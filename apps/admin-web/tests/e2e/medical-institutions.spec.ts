import type { Page, Route, Locator } from '@playwright/test'
import { test, expect, checkStorage, failure } from './auth-api'
import type { components } from '../../src/types/generated/openapi'

test.use({ timezoneId: 'America/New_York', viewport: { width: 1440, height: 900 } })
const path = '/medical-institutions'
const root = '/api/v1' + path
const summary = root + '/summary'
const item: components['schemas']['InstitutionRow'] = {
  id: '10000000000000000000',
  institution_code: 'MI000012',
  institution_name: '明溪示例综合医院',
  institution_type: 1,
  hospital_grade: 1,
  province: '浙江省',
  city: '杭州市',
  contact_name: '林晓',
  contact_phone: '0571-****5678',
  status: 1,
  created_at: '2026-12-17T16:00:00Z',
  updated_at: '2026-12-18T03:12:00Z',
}
const full = '0571-12345678 转 9'
const detail = { ...item, contact_phone: full, remark: '模拟联系备注' }
const other: typeof item = {
  ...item,
  id: '8',
  institution_code: 'MI000008',
  institution_name: '北辰示例社区卫生服务中心',
  institution_type: 4,
  hospital_grade: null,
  province: '北京市',
  city: '北京市',
  contact_name: null,
  contact_phone: null,
  status: 0,
}
function success(route: Route, data: unknown, status = 200) {
  return route.fulfill({
    status,
    json: { code: 'SUCCESS', message: 'ok', data, request_id: 'mi_01' },
  })
}
async function mock(page: Page) {
  const lists: Record<string, string>[] = []
  const writes: unknown[] = []
  const state = {
    lists,
    writes,
    rows: [{ ...item }, { ...other }],
    total: 2,
    reads: 0,
    previews: 0,
    summaries: 0,
    next: 'MI000013',
  }
  await page.route(
    (url) => url.origin === 'http://127.0.0.1:5178' && url.pathname.startsWith(root),
    async (route) => {
      const req = route.request(),
        { pathname, searchParams } = new URL(req.url())
      if (req.method() === 'GET') {
        expect(req.headers()['x-csrf-token']).toBeUndefined()
        if (pathname === root) {
          const params = Object.fromEntries(searchParams)
          lists.push(params)
          return success(route, {
            items: state.rows,
            total: state.total,
            page: Number(params.page),
            page_size: Number(params.page_size),
          })
        }
        if (pathname === summary) {
          expect(searchParams.size).toBe(0)
          state.summaries++
          const enabled = state.rows.filter((row) => row.status === 1).length
          return success(route, {
            total: state.rows.length,
            enabled_count: enabled,
            disabled_count: state.rows.length - enabled,
          } satisfies components['schemas']['InstitutionSummary'])
        }
        if (pathname === root + '/next-code') {
          state.previews++
          return success(route, { institution_code: state.next })
        }
        state.reads++
        if (pathname === root + '/8') return success(route, { ...other, remark: null })
        expect(pathname).toBe(root + '/' + item.id)
        return success(route, detail)
      }
      expect(req.headers()['x-csrf-token']).toBe('test-only-token-1')
      const body = req.postDataJSON()
      writes.push(body)
      if (req.method() === 'POST') {
        expect(pathname).toBe(root)
        state.next = 'MI000015'
        const { remark, contact_phone, ...fields } = body
        const row: typeof item = {
          ...item,
          ...fields,
          id: '14',
          institution_code: 'MI000014',
          contact_phone: contact_phone ? item.contact_phone : null,
        }
        state.rows.unshift(row)
        state.total++
        return success(route, { ...row, contact_phone, remark }, 201)
      }
      expect(req.method()).toBe('PATCH')
      if (pathname.endsWith('/status')) {
        const row = state.rows.find((r) => pathname === root + '/' + r.id + '/status')
        if (!row) throw new Error('错误的状态路径')
        row.status = body.status
        return success(route, {
          ...row,
          contact_phone: row.contact_phone ? full : null,
          remark: null,
        })
      }
      expect(pathname).toBe(root + '/' + item.id)
      return success(route, { ...detail, ...body })
    },
  )
  return state
}
const button = (area: Page | Locator, name: string) =>
  area.getByRole('button', { name, exact: true })
async function choose(page: Page, area: Page | Locator, name: string, label: string) {
  await area.getByRole('combobox', { name, exact: true }).press('Enter')
  await page.getByRole('option', { name: label, exact: true }).click()
}
test('菜单、组合查询、分页、重载、空态及重置', async ({ page, api }, info) => {
  api.signedIn = true
  const state = await mock(page)
  state.total = 21
  await page.goto('/health')
  await button(page, '数据中心').press('Enter')
  const link = page.getByRole('link', { name: '医疗机构' })
  await link.press('Enter')
  await expect(link).toHaveAttribute('aria-current', 'page')
  await expect(page).toHaveURL(path)
  await expect(page.getByRole('heading', { name: '医疗机构管理', level: 1 })).toBeVisible()
  await expect(page.getByText('敬请期待')).toHaveCount(0)
  await expect(page.getByText(item.contact_phone!)).toBeVisible()
  await expect(
    page.getByRole('row').filter({ hasText: item.institution_code }).getByRole('time'),
  ).toHaveText('2026-12-18 00:00:00')
  expect(state.lists).toEqual([{ page: '1', page_size: '20' }])
  await page.screenshot({ path: info.outputPath('list.png') })
  await page.getByLabel('机构名称').fill('示例%_')
  await button(page, '下一页').click()
  await expect.poll(() => state.lists.at(-1)).toEqual({ page: '2', page_size: '20' })
  await page.getByLabel('机构编码').fill('MI000008')
  await choose(page, page, '机构状态', '停用')
  await choose(page, page, '机构类型', '社区卫生服务中心')
  await choose(page, page, '医院等级', '未定级')
  await page.getByLabel('省份').fill('北京市')
  await page.getByLabel('城市').fill('北京市')
  state.total = 0
  state.rows = []
  await button(page, '查询').click()
  await expect(page.getByText('未找到匹配的医疗机构')).toBeVisible()
  const params = {
    page: '1',
    page_size: '20',
    status: '0',
    institution_code: 'MI000008',
    institution_name: '示例%_',
    hospital_grade: '10',
    institution_type: '4',
    province: '北京市',
    city: '北京市',
  }
  expect(state.lists.at(-1)).toEqual(params)
  await page.reload()
  await expect(page.getByText('未找到匹配的医疗机构')).toBeVisible()
  expect(state.lists.at(-1)).toEqual(params)
  await choose(page, page, '每页条数', '100 条 / 页')
  await expect.poll(() => state.lists.at(-1)).toEqual({ ...params, page_size: '100' })
  await button(page, '重置筛选').click()
  await expect(page.getByText('暂无医疗机构')).toBeVisible()
  expect(state.lists.at(-1)).toEqual({ page: '1', page_size: '20' })
})
test('查看与编辑分别读详情，清空资料仅提交变化；列表失败只重查', async ({ page, api }, info) => {
  api.signedIn = true
  const state = await mock(page)
  await page.goto(path)
  const row = page.getByRole('row').filter({ hasText: item.institution_code })
  const dialog = page.getByRole('dialog')
  await button(row, '详情').click()
  await expect(dialog.getByText(full)).toBeVisible()
  await expect(dialog.getByText('模拟联系备注')).toBeVisible()
  await expect(dialog.getByText('2026-12-18 11:12:00')).toBeVisible()
  await page.screenshot({ path: info.outputPath('detail.png') })
  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
  await button(row, '编辑').click()
  await expect(dialog.getByLabel('联系电话')).toHaveValue(full)
  expect(state.reads).toBe(2)
  await expect(dialog.getByRole('switch')).toHaveCount(0)
  await button(dialog, '保存').click()
  await expect(dialog.getByText(/无需保存/)).toBeVisible()
  expect(state.writes).toEqual([])
  await dialog.getByLabel('备注').fill('')
  await dialog.getByLabel('联系人').fill('示例')
  await page.route(
    (url) => url.pathname === root,
    (r) => failure(r, 503, 'INSTITUTION_UNAVAILABLE'),
    { times: 1 },
  )
  await button(dialog, '保存').click()
  await expect(dialog).toBeHidden()
  await expect(page.getByRole('region', { name: '医疗机构列表' }).getByRole('alert')).toContainText(
    '查询失败',
  )
  await button(page, '重试').click()
  await expect(row).toBeVisible()
  expect(state.writes).toEqual([{ remark: null, contact_name: '示例' }])
  await checkStorage(page, full, detail.remark)
})
test('新增预览、联动、校验、重名恢复和正式编码', async ({ page, api }, info) => {
  api.signedIn = true
  const state = await mock(page)
  await page.goto(path)
  await button(page, '新增医疗机构').click()
  const drawer = page.getByRole('dialog')
  const save = button(drawer, '保存')
  await expect(drawer.getByLabel('机构编码')).toHaveValue('MI000013')
  await expect(drawer.getByLabel('机构编码')).not.toBeEditable()
  await expect(drawer.getByRole('switch')).toBeChecked()
  await save.click()
  await expect(drawer.getByText('请输入机构名称')).toBeVisible()
  await drawer.getByLabel('机构名称').fill('示例诊所')
  await choose(page, drawer, '机构类型', '诊所')
  await choose(page, drawer, '省份', '浙江省')
  await choose(page, drawer, '城市', '杭州市')
  await choose(page, drawer, '省份', '江苏省')
  await expect(drawer.getByText('杭州市')).toHaveCount(0)
  await choose(page, drawer, '城市', '南京市')
  await drawer.getByLabel('联系电话').fill('****')
  await save.click()
  await expect(drawer.getByRole('alert')).toContainText('请输入完整')
  await drawer.getByLabel('联系电话').fill(full)
  await drawer.getByRole('switch').press('Space')
  await expect(drawer.getByRole('switch')).not.toBeChecked()
  await expect(drawer.getByRole('switch')).toHaveAttribute('aria-checked', 'false')
  await page.screenshot({ path: info.outputPath('create.png'), animations: 'disabled' })
  await page.setViewportSize({ width: 390, height: 700 })
  await drawer.getByLabel('备注').fill('保留草稿')
  await expect(drawer.getByLabel('机构名称')).not.toBeInViewport()
  await page.route(
    (url) => url.pathname === root,
    (r) => failure(r, 409, 'INSTITUTION_NAME_CONFLICT'),
    { times: 1 },
  )
  await save.click()
  await expect(drawer.getByText(/机构名称已存在/)).toBeVisible()
  await expect(drawer.getByLabel('机构名称')).toBeFocused()
  await expect(drawer.getByText(/机构名称已存在/)).toBeInViewport({ ratio: 1 })
  await expect(drawer.getByLabel('备注')).toHaveValue('保留草稿')
  await expect(drawer.getByLabel('联系电话')).toHaveValue(full)
  await drawer.getByLabel('机构名称').fill('示例分院')
  await save.click()
  await expect(page.getByText(/新增成功.*MI000014/)).toBeVisible()
  await expect(page.getByRole('region', { name: '全局机构概览' })).toContainText('MI000015')
  await expect(page.getByRole('article').filter({ hasText: '停用机构' })).toContainText('2家')
  await expect(page.getByRole('article').filter({ hasText: '机构总数' })).toContainText('3家')
  const list = page.getByRole('region', { name: '医疗机构列表' })
  const created = list.getByRole('row').filter({ hasText: 'MI000014' })
  await expect(created).toContainText('示例分院')
  await expect(created).toContainText('0571-****5678')
  await expect(list).toContainText('共 3 条')
  await expect(list).not.toContainText(full)
  await expect(list).not.toContainText('保留草稿')
  expect(state.summaries).toBe(2)
  expect(state.previews).toBe(3)
  expect(state.writes).toEqual([
    {
      institution_name: '示例分院',
      institution_type: 7,
      province: '江苏省',
      city: '南京市',
      hospital_grade: null,
      contact_phone: full,
      contact_name: null,
      remark: '保留草稿',
      status: 0,
    },
  ])
})
test('预览失败可重试，保存期间不能重复提交，网络中断保留输入并提示核实', async ({ page, api }) => {
  api.signedIn = true
  const state = await mock(page)
  await page.goto(path)
  await expect(page.getByText('MI000013')).toBeVisible()
  await page.route(
    (url) => url.pathname === root + '/next-code',
    (r) => failure(r, 503, 'INSTITUTION_UNAVAILABLE'),
    { times: 1 },
  )
  await button(page, '新增医疗机构').click()
  const drawer = page.getByRole('dialog')
  await button(drawer, '重试').click()
  await drawer.getByLabel('机构名称').fill('临时示例诊所')
  await choose(page, drawer, '机构类型', '诊所')
  let release!: () => void
  const pending = new Promise<void>((resolve) => {
    release = resolve
  })
  let attempts = 0
  await page.route(
    (url) => url.pathname === root,
    async (r) => {
      attempts++
      await pending
      await r.abort('connectionreset')
    },
  )
  const save = button(drawer, '保存')
  await save.click()
  try {
    await expect.poll(() => attempts).toBe(1)
    await expect(save).toBeDisabled()
    await drawer.locator('form').evaluate((form) => {
      if (form instanceof HTMLFormElement) form.requestSubmit()
    })
  } finally {
    release()
  }
  await expect(drawer.getByRole('alert')).toContainText('避免重复提交')
  await expect(drawer.getByLabel('机构名称')).toHaveValue('临时示例诊所')
  expect(attempts).toBe(1)
  expect(state.previews).toBe(2)
})
test('停用保留详情、禁止编辑，启停需确认，取消无请求', async ({ page, api }) => {
  api.signedIn = true
  const state = await mock(page)
  await page.goto(path)
  const row = page.getByRole('row').filter({ hasText: other.institution_code })
  const dialog = page.getByRole('dialog')
  await expect(button(row, '编辑')).toBeDisabled()
  await expect(row.getByText('—').first()).toBeVisible()
  await button(row, '详情').click()
  await expect(dialog.getByText(other.institution_name)).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
  await button(row, '启用').click()
  await expect(dialog).toContainText(other.institution_name)
  await button(dialog, '取消').click()
  await expect(dialog).toBeHidden()
  expect(state.writes).toEqual([])
  await button(row, '启用').press('Enter')
  await button(dialog, '确认启用').press('Enter')
  await expect(dialog).toBeHidden()
  await expect(page.getByRole('article').filter({ hasText: '启用机构' })).toContainText('100%')
  await expect(button(row, '编辑')).toBeEnabled()
  await expect(button(row, '停用')).toBeFocused()
  await button(row, '停用').click()
  await button(dialog, '确认停用').click()
  await expect(button(row, '编辑')).toBeDisabled()
  await expect(button(row, '启用')).toBeFocused()
  await expect(page.getByRole('article').filter({ hasText: '启用机构' })).toContainText('50%')
  expect(state.writes).toEqual([{ status: 1 }, { status: 0 }])
  expect(state.summaries).toBe(3)
  expect(state.lists).toHaveLength(3)
})
test('编辑刷新后焦点返回发起操作，筛选后原行消失则回到列表', async ({ page, api }) => {
  api.signedIn = true
  const state = await mock(page)
  await page.goto(path + '?status=1')
  const row = page.getByRole('row').filter({ hasText: item.institution_code })
  const drawer = page.getByRole('dialog')
  await button(row, '编辑').press('Enter')
  await drawer.getByLabel('备注').fill('已更新')
  await button(drawer, '保存').press('Enter')
  await expect(drawer).toBeHidden()
  await expect(button(row, '编辑')).toBeFocused()
  await button(row, '停用').press('Enter')
  await page.route(
    (url) => url.pathname === root,
    (r) => success(r, { items: [], total: 0, page: 1, page_size: 20 }),
    { times: 1 },
  )
  await button(drawer, '确认停用').press('Enter')
  await expect(page.getByText('未找到匹配的医疗机构')).toBeVisible()
  await expect(page.getByRole('region', { name: '医疗机构列表' })).toBeFocused()
  expect(state.writes).toEqual([{ remark: '已更新' }, { status: 0 }])
})
test('并发停用后不可继续提交，离开时可放弃草稿', async ({ page, api }) => {
  api.signedIn = true
  const state = await mock(page)
  await page.goto(path)
  await button(page, '编辑').first().click()
  const drawer = page.getByRole('dialog')
  await drawer.getByLabel('机构名称').fill('新名称')
  await button(drawer, '取消').click()
  await button(page, '继续填写').click()
  await page.route(
    (url) => url.pathname === root + '/' + item.id,
    (r) => failure(r, 409, 'INSTITUTION_DISABLED'),
    { times: 1 },
  )
  await button(drawer, '保存').click()
  await expect(drawer.getByRole('alert')).toContainText('已停用')
  await expect(button(drawer, '保存')).toHaveCount(0)
  await button(drawer, '关闭').click()
  await button(page, '放弃修改').click()
  await expect(drawer).toHaveCount(0)
  await expect.poll(() => state.lists.length).toBe(2)
})
test('未登录跳转、权限失败与重试、加载和超时提示', async ({ page, api }) => {
  const state = await mock(page)
  await page.goto(path)
  await expect(page).toHaveURL('/login')
  expect(state.lists).toHaveLength(0)
  expect(state.summaries).toBe(0)
  api.signedIn = true
  await page.route(
    (url) => url.pathname === root,
    (r) => failure(r, 403, 'AUTH_FORBIDDEN'),
    { times: 1 },
  )
  await page.goto(path)
  await expect(page.getByRole('alert')).toContainText('没有访问权限')
  await page.route(
    (url) => url.pathname === root,
    (r) => failure(r, 422, 'COMMON_VALIDATION_ERROR'),
    { times: 1 },
  )
  await button(page, '重试').click()
  await expect(page.getByRole('alert')).toContainText('查询条件无效')
  await page.route(
    (url) => url.pathname === root,
    (r) => r.abort('timedout'),
    { times: 1 },
  )
  await button(page, '重试').click()
  await expect(page.getByRole('alert')).toContainText(/连接失败|请求超时/)
  await button(page, '重试').click()
  await expect(page.getByText(item.institution_name)).toBeVisible()
})
test('全局概览独立于筛选与分页，地区可选可输入，序号随页码变化', async ({ page, api }, info) => {
  api.signedIn = true
  const state = await mock(page)
  state.rows.push(
    ...([2, 3, 6] as const).map((type, i) => ({
      ...item,
      id: String(i + 1),
      institution_code: 'MI00000' + (i + 1),
      institution_type: type,
      institution_name: ['松林示例专科医院', '南溪示例中医院', '云杉示例体检中心'][i]!,
      hospital_grade: i === 2 ? (10 as const) : (4 as const),
    })),
  )
  state.total = 5
  await page.goto(path)
  const overview = page.getByRole('region', { name: '全局机构概览' })
  await expect(overview).toContainText('MI000013')
  await expect(overview).toContainText('80%')
  await expect(overview).toContainText('5家')
  await expect(overview).toContainText('4家')
  await expect(overview).toContainText('1家')
  await expect(page.getByRole('row').filter({ hasText: 'MI000003' })).toContainText('未定级')
  await page.screenshot({
    path: info.outputPath('overview.png'),
    animations: 'disabled',
    fullPage: true,
  })
  await expect(page.getByRole('heading', { name: '医疗机构列表', exact: true })).toBeVisible()
  await page.setViewportSize({ width: 1920, height: 1000 })
  const table = page.getByRole('table')
  const widths = await table
    .getByRole('columnheader')
    .evaluateAll((headers) => headers.map((h) => h.getBoundingClientRect().width))
  expect(widths[2]!).toBeLessThan(2 * widths[3]!)
  expect(widths[7]!).toBeGreaterThan(140)
  await page.screenshot({ path: info.outputPath('wide.png'), animations: 'disabled' })
  await page.getByLabel('省份').fill('浙江')
  await page.getByRole('option', { name: '浙江省' }).click()
  await page.getByLabel('城市').fill('杭州')
  await page.getByRole('option', { name: '杭州市' }).click()
  await page.getByLabel('省份').fill('江苏省')
  await expect(page.getByLabel('城市')).toHaveValue('')
  await page.getByLabel('城市').fill('南京市')
  await choose(page, page, '机构状态', '停用')
  state.rows = [other]
  state.total = 21
  await button(page, '查询').click()
  await expect
    .poll(() => state.lists.at(-1))
    .toEqual({ page: '1', page_size: '20', province: '江苏省', city: '南京市', status: '0' })
  await button(page, '下一页').click()
  await expect(page.getByRole('cell', { name: '21', exact: true })).toBeVisible()
  await expect(overview).toContainText('80%')
  expect(state.summaries).toBe(1)
  expect(state.lists).toHaveLength(3)
  expect(state.previews).toBe(1)
})
test('统计和编码失败可分别重试，零机构不显示虚假比例，不影响列表', async ({ page, api }) => {
  api.signedIn = true
  const state = await mock(page)
  state.rows = []
  state.total = 0
  await page.route(
    (url) => url.pathname === summary,
    (r) => failure(r, 503, 'INSTITUTION_UNAVAILABLE'),
    { times: 1 },
  )
  await page.route(
    (url) => url.pathname === root + '/next-code',
    (r) => failure(r, 503, 'INSTITUTION_UNAVAILABLE'),
    { times: 1 },
  )
  await page.goto(path)
  await expect(page.getByText('暂无医疗机构')).toBeVisible()
  const overview = page.getByRole('region', { name: '全局机构概览' })
  await expect(overview).not.toContainText('0家')
  await button(overview, '重试统计').click()
  await expect(overview).toContainText('0家')
  await expect(overview).toContainText('启用占比 —')
  await button(overview, '重试获取编码').click()
  await expect(overview).toContainText('MI000013')
  expect(state.lists).toHaveLength(1)
  expect(state.writes).toEqual([])
})
test('带筛选直接进入时汇总不带参数，异常计数只重试汇总', async ({ page, api }) => {
  api.signedIn = true
  const state = await mock(page)
  state.rows = [other]
  state.total = 1
  const responses = [
    { total: 6, enabled_count: 3, disabled_count: 2 },
    { total: 6, enabled_count: 7, disabled_count: -1 },
    { total: 6, enabled_count: 3.5, disabled_count: 2.5 },
    { total: 6, enabled_count: 5, disabled_count: 1 },
  ]
  let calls = 0
  await page.route(
    (url) => url.pathname === summary,
    (route) => {
      expect(route.request().method()).toBe('GET')
      expect(new URL(route.request().url()).search).toBe('')
      return success(route, responses[calls++])
    },
  )
  await page.goto(path + '?status=0&page_size=10')
  const overview = page.getByRole('region', { name: '全局机构概览' })
  await expect(page.getByText('共 1 条')).toBeVisible()
  await expect(overview).toContainText('MI000013')
  for (let i = 1; i < responses.length; i++) {
    const retry = button(overview, '重试统计')
    await expect(retry).toBeVisible()
    await expect(overview).not.toContainText('6家')
    expect(calls).toBe(i)
    await retry.click()
  }
  await expect(overview).toContainText('6家')
  await expect(overview).toContainText('83.3%')
  expect(calls).toBe(4)
  expect(state.lists).toEqual([{ page: '1', page_size: '10', status: '0' }])
  expect(state.previews).toBe(1)
  expect(state.writes).toEqual([])
})
test('长文本、深色、窄屏与缩放不遮挡关键操作', async ({ page, api }, info) => {
  api.signedIn = true
  const state = await mock(page)
  state.rows[0]!.institution_name = '示例医疗机构'.repeat(15)
  await page.goto(path)
  await page.getByRole('row').filter({ hasText: item.institution_code }).waitFor()
  for (const width of [1024, 800, 390, 320]) {
    await page.setViewportSize({ width, height: 740 })
    await page.screenshot({
      path: info.outputPath('width-' + width + '.png'),
      animations: 'disabled',
    })
    await expect(button(page, '新增医疗机构')).toBeInViewport()
    await expect(button(page, '详情').first()).toBeInViewport({ ratio: 1 })
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width)
    await expect(button(page, '停用').first()).toBeInViewport({ ratio: 1 })
  }
  await button(page, '高级筛选').click()
  await expect(page.getByLabel('省份')).toBeVisible()
  await choose(page, page, '机构状态', '停用')
  await page.getByRole('button', { name: /收起筛选/ }).click()
  await expect(page.getByRole('button', { name: /高级筛选.*1/ })).toBeVisible()
  await button(page, '新增医疗机构').click()
  const drawer = page.getByRole('dialog')
  await expect(drawer.getByLabel('机构编码')).toHaveValue('MI000013')
  await expect(button(drawer, '保存')).toBeInViewport({ ratio: 1 })
  await page.screenshot({ path: info.outputPath('mobile-form.png'), animations: 'disabled' })
  await page.keyboard.press('Escape')
  await expect(drawer).toBeHidden()
  await page.setViewportSize({ width: 1280, height: 850 })
  await page.evaluate(() => {
    document.documentElement.style.zoom = '125%'
    document.documentElement.classList.add('dark')
  })
  await expect(button(page, '详情').first()).toBeInViewport({ ratio: 1 })
  await page.screenshot({ path: info.outputPath('zoom-dark.png') })
})
test('S6 仅新增从首页创建机构，保存不读取任何机构数据', async ({ page, api }, info) => {
  api.signedIn = true
  await page.route('**/api/v1/admin-users/me/permissions', (r) =>
    success(r, { is_admin: false, permissions: ['medical_institutions.create'] }),
  )
  const s = await mock(page)
  await page.goto('/')
  await expect(page).toHaveURL(path)
  await expect(button(page, '新增医疗机构')).toBeVisible()
  await expect(page.getByRole('table')).toHaveCount(0)
  await button(page, '新增医疗机构').click()
  const d = page.getByRole('dialog')
  await expect(d.getByLabel('机构编码')).toHaveValue(s.next)
  await d.getByLabel('机构名称').fill('明溪示例诊所')
  await choose(page, d, '机构类型', '诊所')
  await d.getByLabel('联系电话').fill(full)
  await d.getByLabel('备注').fill('新增样例')
  await button(d, '保存').click()
  await expect(page.getByText(/新增成功.*MI000014/)).toBeVisible()
  await expect(d).toHaveCount(0)
  await page.screenshot({ path: info.outputPath('create-only.png') })
  expect(s.writes).toHaveLength(1)
  expect(s.previews).toBeGreaterThan(0)
  expect([s.reads, s.summaries, s.lists.length]).toEqual([0, 0, 0])
})
for (const change of [false, true]) {
  test('S6 查看与单项写入隔离 ' + (change ? '启停' : '编辑'), async ({ page, api }) => {
    api.signedIn = true
    const permissions = [
      'medical_institutions.view',
      'medical_institutions.' + (change ? 'change_status' : 'update'),
    ].sort()
    await page.route('**/api/v1/admin-users/me/permissions', (r) =>
      success(r, { is_admin: false, permissions }),
    )
    const s = await mock(page)
    await page.goto(path)
    const row = page.getByRole('row').filter({ hasText: item.institution_code })
    await expect(row).toBeVisible()
    await expect(button(page, '新增医疗机构')).toHaveCount(0)
    await expect(button(row, change ? '编辑' : '停用')).toHaveCount(0)
    const trigger = button(row, change ? '停用' : '编辑')
    await expect(trigger).toBeVisible()
    await trigger.click()
    const d = page.getByRole('dialog')
    if (change) await button(d, '确认停用').click()
    else {
      await expect(d.getByRole('switch')).toHaveCount(0)
      await d.getByLabel('联系人').fill('陈老师')
      await button(d, '保存').click()
    }
    await expect.poll(() => s.writes.length).toBe(1)
    expect(s.writes[0]).toEqual(change ? { status: 0 } : { contact_name: '陈老师' })
    expect(s.previews).toBe(0)
  })
}
