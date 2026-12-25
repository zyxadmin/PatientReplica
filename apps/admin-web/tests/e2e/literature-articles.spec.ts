import {
  test,
  expect,
  btn,
  results,
  opened,
  first,
  article,
  source,
  type S,
} from './literature-search-api'

const literal = {
  ...article,
  title: '<b>Retraction notice sample</b>',
  authors: '<i>Li J</i>',
  abstract: '<img src="https://outside.invalid/pixel">Literal <script>window.print()</script>',
}
for (const width of [1440, 800, 390, 320]) {
  test(
    '宽度 ' + width + ' 的当页详情使用纯文本，风险与操作可见，Esc 还焦点',
    async ({ page, lit, context }) => {
      await page.setViewportSize({ width, height: 760 })
      await opened(lit, { ...first, items: [literal] })
      const list = results(page)
      await expect(list).toContainText(literal.title)
      await expect(list).toContainText(/未核实/)
      if (width >= 1280)
        for (const text of [
          literal.authors,
          'Example Journal',
          'MED',
          '847521',
          '2024-05-03',
          'Systematic Review',
          'eng',
          'cc by-nc',
          '未发现撤稿标记',
        ]) {
          await expect(list).toContainText(text)
        }
      const open = btn(list, '详情')
      await open.scrollIntoViewIfNeeded()
      await expect(open).toBeInViewport({ ratio: 1 })
      await open.press('Enter')
      const detail = page.getByRole('dialog', { name: '文献详情' })
      await expect(detail).toBeVisible()
      for (const text of [
        literal.title,
        literal.authors,
        literal.abstract,
        'Example Journal',
        'Example Publisher',
        source.host,
        'MED',
        '847521',
        'PMC7102',
        '10.0000/sample',
        '2024-05-03',
        'eng',
        'Systematic Review',
        'Review',
        'cc by-nc',
      ]) {
        await expect(detail).toContainText(text)
      }
      await expect(detail.locator('img,iframe,script,object,embed')).toHaveCount(0)
      for (const label of [
        /开放获取.{0,5}是/,
        /站内全文.{0,5}是/,
        /商[业用].{0,8}未核实/,
        /未发现撤稿标记/,
      ])
        await expect(detail).toContainText(label)
      const link = detail.getByRole('link', { name: '原始出处' })
      await expect(link).toHaveAttribute('href', article.landing_url!)
      await expect(link).toHaveAttribute('target', '_blank')
      for (const word of ['noreferrer', 'noopener'])
        await expect(link).toHaveAttribute('rel', new RegExp('\\b' + word + '\\b'))
      await expect(detail.getByRole('link')).toHaveCount(1)
      await expect(btn(detail, '复制 DOI')).toBeEnabled()
      await expect(page.getByRole('button', { name: /下载|批选|采集|翻译/ })).toHaveCount(0)
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width)
      expect(await detail.evaluate((d) => d.scrollWidth <= d.clientWidth + 1)).toBe(true)
      expect(context.pages()).toHaveLength(1)
      await page.keyboard.press('Escape')
      await expect(detail).toBeHidden()
      await expect(open).toBeFocused()
      expect(lit.seen).toHaveLength(3)
    },
  )
}
test('仅主动打开校验过的落地页，拦截新窗口首请求且无来源、私密头或 opener', async ({
  page,
  lit,
  context,
}) => {
  await opened(lit)
  await btn(results(page), '详情').click()
  const link = page.getByRole('link', { name: '原始出处' })
  await expect(link).toHaveAttribute('href', article.landing_url!)
  const openedUrls: string[] = []
  await context.route(article.landing_url!, async (route) => {
    const req = route.request()
    const headers = req.headers()
    expect(req.isNavigationRequest()).toBe(true)
    expect(req.method()).toBe('GET')
    expect(
      Object.keys(headers).filter((h) => /referer|authorization|x-csrf|x-literature|x-ods/.test(h)),
    ).toEqual([])
    openedUrls.push(req.url())
    await route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Fixture</title>' })
  })
  expect(openedUrls).toHaveLength(0)
  const popup = page.waitForEvent('popup')
  await link.click()
  const tab = await popup
  await tab.waitForLoadState()
  expect(await tab.evaluate(() => window.opener === null && document.referrer === '')).toBe(true)
  expect(openedUrls).toEqual([article.landing_url])
  await tab.close()
  expect(lit.seen).toHaveLength(3)
})
const sparse: S['Article'] = {
  ...article,
  source: 'PPR',
  id: 'PPR4321',
  pmid: null,
  pmcid: null,
  doi: null,
  authors: null,
  abstract: null,
  publication_date: '2021',
  date_precision: 'year',
  language: null,
  publication_types: [],
  license: null,
  open_access: null,
  in_epmc: null,
  landing_url: null,
  retraction_status: 'unknown',
}
test('非 MED 与缺标识记录分别处理，年月精度不补日，未知不冒充否或已审核', async ({ page, lit }) => {
  await opened(lit, {
    ...first,
    items: [
      sparse,
      {
        ...sparse,
        title: 'No identifier',
        source: null,
        id: null,
        missing_identifier: true,
        publication_date: '2022-09',
        date_precision: 'month',
      },
    ],
  })
  const d = page.getByRole('dialog', { name: '文献详情' })
  await btn(results(page), '详情').first().click()
  await expect(d).toContainText(/PPR.*PPR4321/)
  await expect(d).not.toContainText(/PMID.{0,5}PPR4321|2021[-/]01|2021年1月/)
  await expect(d).toContainText('2021')
  for (const label of ['摘要', 'DOI', '许可', 'PMID', '开放获取', '站内全文', '撤稿']) {
    await expect(d).toContainText(new RegExp(label + '.{0,8}(未提供|未知)'))
  }
  await expect(d.getByRole('link')).toHaveCount(0)
  await page.keyboard.press('Escape')
  await btn(results(page), '详情').last().click()
  await expect(d).toContainText('No identifier')
  await expect(d).toContainText(/缺少标识|标识缺失|无法追溯/)
  await expect(d).toContainText('2022-09')
  await expect(d).not.toContainText('2022-09-01')
  await expect(d.getByRole('link')).toHaveCount(0)
  expect(lit.seen).toHaveLength(3)
})
