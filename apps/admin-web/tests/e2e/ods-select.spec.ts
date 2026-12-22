import type { Page } from '@playwright/test'
import { test, expect, institution, prefix, success } from './ods-api'

const combo = (page: Page, name: string) => page.getByRole('combobox', { name, exact: true })
const option = (page: Page, name: string) => page.getByRole('option', { name, exact: true })
const query = (page: Page) => page.getByRole('button', { name: '查询', exact: true }).click()

async function choose(page: Page, label: string, value: string) {
  await combo(page, label).press('Enter')
  await option(page, value).click()
}

test('导入状态区分等待中与全部，分页仅刷新一次', async ({ page, reads }, info) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/ods')
  const requests = () => reads.filter((r) => r.pathname === prefix + '/import-batches')
  const status = combo(page, '导入状态')
  await expect(page.getByText('十二月随访汇总')).toBeVisible()
  await status.press('Enter')
  await expect(option(page, '全部状态')).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByRole('option')).toHaveCount(8)
  await page.screenshot({ path: info.outputPath('status.png'), animations: 'disabled' })
  await status.press('ArrowDown')
  await status.press('Enter')
  await expect(status).toHaveAttribute('aria-expanded', 'false')
  expect(requests()).toHaveLength(1)
  await query(page)
  await expect(page.getByText(/没有匹配的导入批次/)).toBeVisible()
  expect(requests().at(-1)?.searchParams.get('status')).toBe('0')
  await choose(page, '导入状态', '全部状态')
  await query(page)
  await expect(page.getByText('十二月随访汇总')).toBeVisible()
  expect(requests().at(-1)?.searchParams.has('status')).toBe(false)
  const count = requests().length
  await combo(page, '导入批次列表每页条数').press('Enter')
  await expect(option(page, '20 条 / 页')).toHaveAttribute('aria-selected', 'true')
  await option(page, '100 条 / 页').hover()
  await page.screenshot({ path: info.outputPath('pagination.png'), animations: 'disabled' })
  await option(page, '100 条 / 页').click()
  await expect.poll(() => requests().at(-1)?.searchParams.get('page_size')).toBe('100')
  await expect(page.getByText('十二月随访汇总')).toBeVisible()
  expect(requests().at(-1)?.searchParams.get('page')).toBe('1')
  expect(requests()).toHaveLength(count + 1)
})

test('机构搜索与清空仅影响筛选，上传必须选择具体机构', async ({ page, reads }, info) => {
  await page.goto('/ods')
  const picker = combo(page, '医疗机构')
  const latest = () => reads.filter((r) => r.pathname === prefix + '/import-batches').at(-1)
  await picker.click()
  await expect(option(page, '全部机构')).toBeVisible()
  await expect(option(page, institution.institution_name)).toBeVisible()
  await page.screenshot({ path: info.outputPath('institutions.png'), animations: 'disabled' })
  const search = page.waitForRequest(
    (r) => new URL(r.url()).searchParams.get('institution_name') === '澄川',
  )
  await picker.fill('澄川')
  await search
  await option(page, institution.institution_name).click()
  await query(page)
  await expect.poll(() => latest()?.searchParams.get('institution_id')).toBe(institution.id)
  await picker.click()
  await option(page, '全部机构').click()
  await query(page)
  await expect.poll(() => latest()?.searchParams.has('institution_id')).toBe(false)
  await page.getByRole('button', { name: '新建导入批次' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('combobox', { name: '医疗机构' }).click()
  await expect(option(page, institution.institution_name)).toBeVisible()
  await expect(option(page, '全部机构')).toHaveCount(0)
})

test('无可选机构时仍显示全部机构，查询不带机构 ID，上传保留必选提示', async ({
  page,
  reads,
}, info) => {
  await page.route('**/api/v1/medical-institutions?*', (route) =>
    success(route, { items: [], page: 1, page_size: 20, total: 0 }),
  )
  const list = () => page.waitForResponse('**/api/v1/medical-institutions?*')
  await Promise.all([list(), page.goto('/ods')])
  const form = page.getByRole('form', { name: '批次筛选' })
  await expect(page.getByText('十二月随访汇总')).toBeVisible()
  await expect(combo(page, '医疗机构')).toHaveAttribute('aria-expanded', 'false')
  await page.screenshot({ path: info.outputPath('empty.png'), animations: 'disabled' })
  await expect(form.getByText('全部机构', { exact: true })).toBeVisible()
  const batches = () => reads.filter((r) => r.pathname === prefix + '/import-batches')
  const count = batches().length
  await query(page)
  await expect.poll(() => batches().length).toBe(count + 1)
  expect(batches().at(-1)?.searchParams.has('institution_id')).toBe(false)
  await Promise.all([list(), page.getByRole('button', { name: '新建导入批次' }).click()])
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByText('请选择已启用机构', { exact: true })).toBeVisible()
  await dialog.getByRole('combobox', { name: '医疗机构' }).fill('空机构')
  await expect(page.getByText('未找到医疗机构').filter({ visible: true })).toHaveCount(1)
  await expect(option(page, '全部机构')).toHaveCount(0)
})

test('窄屏长机构名不撑宽页面，可加载下一页并按机构 ID 查询', async ({ page, reads }, info) => {
  const name = '澄川示范医院' + '虚构机构名称'.repeat(8)
  const more = {
    ...institution,
    id: '121',
    institution_code: 'MI000021',
    institution_name: '云桥模拟医院',
  }
  const first = Array.from({ length: 20 }, (_, i) => ({
    ...institution,
    id: String(101 + i),
    institution_code: 'MI' + String(i + 1).padStart(6, '0'),
    institution_name: i ? '示范机构' + i : name,
  }))
  await page.route('**/api/v1/medical-institutions?*', (route) => {
    const n = Number(new URL(route.request().url()).searchParams.get('page'))
    return success(route, { items: n === 1 ? first : [more], page: n, page_size: 20, total: 21 })
  })
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/ods')
  await combo(page, '医疗机构').click()
  await expect(option(page, name)).toBeInViewport({ ratio: 1 })
  expect(await option(page, name).evaluate((item) => item.scrollWidth <= item.clientWidth)).toBe(
    true,
  )
  await page.screenshot({ path: info.outputPath('long-name.png'), animations: 'disabled' })
  await page.getByRole('button', { name: '加载更多机构' }).click()
  await expect(option(page, more.institution_name)).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await option(page, more.institution_name).click()
  await query(page)
  await expect.poll(() => reads.at(-1)?.searchParams.get('institution_id')).toBe(more.id)
})

test('异常筛选保留数值和重置语义，暗色窄屏可以键盘收起', async ({ page, reads }, info) => {
  await page.goto('/ods?tab=issues')
  const latest = () => reads.filter((r) => r.pathname === prefix + '/import-errors').at(-1)
  await choose(page, '严重程度', '质量提示')
  await choose(page, '异常层级', '行')
  await choose(page, '处理状态', '未解决')
  await query(page)
  await expect.poll(() => latest()?.searchParams.get('status')).toBe('0')
  expect(latest()?.searchParams.get('severity')).toBe('2')
  expect(latest()?.searchParams.get('error_level')).toBe('3')
  await page.getByRole('button', { name: '重置', exact: true }).click()
  await expect.poll(() => latest()?.searchParams.has('status')).toBe(false)
  expect(latest()?.searchParams.has('severity')).toBe(false)
  expect(latest()?.searchParams.has('error_level')).toBe(false)
  await page.getByRole('button', { name: '切换到暗色主题' }).click()
  await page.setViewportSize({ width: 390, height: 844 })
  await page.reload()
  const state = combo(page, '处理状态')
  await state.press('Enter')
  await expect(option(page, '全部状态')).toHaveAttribute('aria-selected', 'true')
  await expect(option(page, '已解决')).toBeInViewport({ ratio: 1 })
  await page.screenshot({ path: info.outputPath('issues-dark.png'), animations: 'disabled' })
  await state.press('Escape')
  await expect(state).toHaveAttribute('aria-expanded', 'false')
  await expect(state).toBeFocused()
})
