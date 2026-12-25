import { failure } from './auth-api'
import {
  test,
  expect,
  btn,
  entry,
  main,
  visibleRecipient,
  visibleWords,
  run,
  more,
  field,
  choose,
  show,
  results,
  defaults,
  source,
  disease,
  standard,
  bySource,
  count,
  first,
  endpoints,
  submitted,
  type Query,
} from './literature-search-api'

for (const path of ['/', '/knowledge/documents', '/knowledge/retrieval']) {
  test(
    '仅检索用户从 ' + path + ' 进入唯一业务页，刷新仍可用且无维护入口',
    async ({ page, lit }) => {
      lit.options()
      await lit.open(path)
      const nav = page.getByRole('navigation', { name: '主导航' })
      await expect(nav.getByRole('link', { name: '文献检索' })).toHaveAttribute(
        'aria-current',
        'page',
      )
      await expect(nav.getByRole('link')).toHaveText(['文献检索', '系统状态'])
      await expect(btn(main(page), '病种管理')).toHaveCount(0)
      await expect(main(page)).toContainText(source.host)
      lit.options()
      await page.reload()
      await expect(main(page)).toContainText(source.host)
      expect(lit.seen).toEqual([endpoints.options, endpoints.options])
    },
  )
}
test('菜单搜索回车进入业务页，加载失败与无源分开，重试只读选项', async ({ page, lit }) => {
  await page.goto('/health')
  const filter = page.getByRole('searchbox', { name: '搜索菜单' })
  await filter.fill('文献检索')
  await expect(page.getByRole('link', { name: '文献检索' })).toHaveAttribute('href', entry)
  lit.plan({ key: endpoints.options, reply: (r) => failure(r, 503, 'SOURCE_UNAVAILABLE') })
  await filter.press('Enter')
  await expect(main(page).getByRole('alert')).toContainText(/加载失败|暂不可用/)
  await expect(main(page)).not.toContainText(/暂无可用|private-server-detail/)
  lit.options({ ...defaults, sources: [] })
  await btn(main(page), '重试').click()
  await expect(main(page)).toContainText(/暂无可用数据源|未启用数据源/)
  await expect(run(page)).toBeDisabled()
  expect(lit.seen).toEqual([endpoints.options, endpoints.options])
})
test('无权直达不能读取选项、维护或发起查询', async ({ page, lit }) => {
  lit.permissions = []
  await page.goto(entry)
  await expect(page.getByRole('heading', { name: '暂无访问权限' })).toBeVisible()
  await expect(page.getByRole('link', { name: '文献检索' })).toHaveCount(0)
  await expect(run(page)).toHaveCount(0)
  expect(lit.seen).toEqual([])
})
test('唯一非默认接收方及隐私提示在提交前可见，能力收窄时不沿用固定枚举', async ({ page, lit }) => {
  const custom = {
    ...source,
    host: 'reader.example.org',
    is_default: false,
    capabilities: { ...source.capabilities, publication_types: ['Guideline'] },
  }
  await lit.ready({ ...defaults, sources: [custom] })
  await choose(page, 'Chronic obstructive')
  await more(page).click()
  await expect(field(page, 'Guideline')).toBeEnabled()
  await expect(field(page, 'Meta-Analysis')).toHaveCount(0)
  await expect(main(page)).not.toContainText(/历史检索|方向管理|模板管理|种族|地区/)
  expect(lit.seen).toEqual([endpoints.options])
  await visibleRecipient(page, custom)
  await visibleWords(main(page), disease.keywords)
  lit.count({ ...count, host: custom.host })
  await run(page).click()
  await expect(results(page)).toContainText(custom.host)
})
test('默认条件只按病种版本计数，表达式来自服务端，明确点击才读取列表', async ({ page, lit }) => {
  await submitted(lit)
  const result = results(page)
  await expect(main(page)).toContainText(/排除.{0,6}撤稿/)
  await expect(result).toContainText(source.name)
  await expect(result).toContainText(/2026[-/年]12[-/月]21/)
  await expect(result).toContainText(disease.name_zh)
  await btn(result, '查看检索式').click()
  await expect(result).toContainText(count.effective_query)
  await expect(result.getByRole('textbox', { name: '检索式' })).not.toBeEditable()
  await more(page).click()
  for (const label of ['开放获取', 'Europe PMC 站内全文'])
    await expect(field(page, label)).toBeChecked()
  const license = main(page).getByRole('group', { name: '许可' })
  await expect(license).toContainText('不限')
  await expect(license).toContainText(/未核实|暂不支持/)
  await expect(license).toContainText(/商用|商业/)
  await expect(license.getByRole('checkbox', { name: /CC/ })).toHaveCount(0)
  expect(lit.seen).toEqual([endpoints.options, endpoints.count])
  lit.list()
  await show(page).click()
  await expect(result).toContainText(first.items[0]!.title!)
  await btn(main(page), '重置').click()
  await expect(result).toBeHidden()
  await expect(run(page)).toBeDisabled()
  expect(lit.seen).toHaveLength(3)
})
test('中英文别名本地筛选，非法年份阻断，重复参数和附加词在计数列表中一致，重置回默认', async ({
  page,
  lit,
}) => {
  await lit.ready()
  await choose(page, 'COPD')
  await field(page, '起始年份').fill('2024')
  await expect(run(page)).toBeDisabled()
  await field(page, '结束年份').fill('2023')
  await expect(run(page)).toBeDisabled()
  await field(page, '结束年份').fill('2025')
  await field(page, '英文').check()
  await more(page).click()
  for (const label of ['Systematic Review', 'Meta-Analysis', 'MED'])
    await field(page, label).check()
  await expect(
    main(page).getByRole('group', { name: '文献类型' }).getByLabel('不限'),
  ).not.toBeChecked()
  await field(page, '开放获取').uncheck()
  const words = { extra_terms: ['pulmonary care'] }
  lit.trackWords(words)
  await field(page, '附加词').fill('pulmonary care')
  await visibleWords(main(page), [...disease.keywords, ...words.extra_terms])
  const query: Query = {
    ...standard,
    year_from: 2024,
    year_to: 2025,
    languages: ['eng'],
    publication_types: ['Systematic Review', 'Meta-Analysis'],
    sources: ['MED'],
    open_access: false,
  }
  const tailored = {
    ...count,
    effective_query: count.effective_query.replace(
      'OPEN_ACCESS:Y',
      '(TITLE_ABS:"pulmonary care") AND PUB_YEAR:[2024 TO 2025] AND LANG:eng AND (PUB_TYPE:"Systematic Review" OR PUB_TYPE:"Meta-Analysis") AND SRC:MED',
    ),
  }
  lit.count(tailored, query, words)
  await run(page).click()
  await expect(results(page)).toContainText('63')
  lit.list({ ...first, ...tailored }, null, query, words)
  await show(page).click()
  await expect(results(page)).toContainText('Pulmonary sample')
  await btn(main(page), '重置').click()
  await expect(results(page)).toBeHidden()
  await expect(field(page, '起始年份')).toHaveValue('')
  await choose(page, disease.name_zh)
  lit.count()
  await run(page).click()
  await expect(results(page)).toContainText('63')
  expect(lit.seen).toEqual([endpoints.options, endpoints.count, endpoints.list, endpoints.count])
})
test('临时词与病种互斥，附加词合并，翻页仅转交凭据，离开清除内存', async ({ page, lit }) => {
  await lit.ready()
  await choose(page)
  await field(page, '临时词模式').check()
  await expect(run(page)).toBeDisabled()
  const words = { temporary_terms: ['肺康复', 'rehabilitation'], extra_terms: ['oxygen therapy'] }
  lit.trackWords(words)
  await field(page, '临时词').fill(words.temporary_terms.join('\n'))
  await more(page).click()
  await field(page, '附加词').fill('oxygen therapy')
  await field(page, 'Europe PMC 站内全文').uncheck()
  await visibleRecipient(page, source)
  await visibleWords(main(page), [...words.temporary_terms, ...words.extra_terms])
  await lit.clean()
  expect(lit.seen).toEqual([endpoints.options])
  const query = { ...bySource, in_epmc: false }
  const data = {
    ...count,
    disease_id: null,
    disease_version: null,
    effective_query:
      '((TITLE_ABS:"肺康复" OR TITLE_ABS:"rehabilitation") AND (TITLE_ABS:"oxygen therapy") AND OPEN_ACCESS:Y) NOT PUB_TYPE:"Retracted Publication"',
  }
  lit.count(data, query, words)
  await run(page).click()
  await expect(results(page)).toContainText('63')
  lit.list({ ...first, ...data }, null, query, words)
  await show(page).click()
  await expect(results(page)).toContainText('Pulmonary sample')
  await lit.clean()
  lit.list(
    {
      ...first,
      ...data,
      items: [{ ...first.items[0]!, title: 'Page two' }],
      next_cursor: null,
      cursor_fingerprint: null,
    },
    first.next_cursor,
    query,
    words,
  )
  await btn(main(page), '下一页').click()
  await expect(results(page)).toContainText('Page two')
  await lit.clean()
  await page.getByRole('link', { name: '系统状态' }).click()
  await expect(page).toHaveURL('/health')
  lit.options()
  await page.goBack()
  await expect(main(page)).toContainText(source.host)
  await expect(main(page)).not.toContainText(/肺康复|rehabilitation|Page two/)
  await expect(results(page)).toBeHidden()
  await expect(run(page)).toBeDisabled()
})
test('临时词和附加词拒绝语法、敏感模式和超限输入，无联想、计数或持久化', async ({ page, lit }) => {
  await lit.ready()
  await field(page, '临时词模式').check()
  await more(page).click()
  lit.trackWords({ temporary_terms: ['asthma'] })
  for (const label of ['临时词', '附加词']) {
    await field(page, '临时词').fill('asthma')
    for (const value of [
      'TITLE_ABS:example',
      'alpha OR beta',
      '患者编号示例',
      'example@invalid.test',
      'a'.repeat(81),
      'a\nb\nc\nd\ne\nf',
    ]) {
      const parts = value.split('\n')
      lit.secrets.add(value)
      // 六个单字母分别匹配会误报普通流量，另检查完整数组、词头与多行原文。
      if (parts.length === 1)
        lit.trackWords(label === '临时词' ? { temporary_terms: parts } : { extra_terms: parts })
      else {
        lit.secrets.add(JSON.stringify(parts))
        const invalid =
          label === '临时词'
            ? { temporary_terms: parts }
            : { temporary_terms: ['asthma'], extra_terms: parts }
        lit.secrets.add(Buffer.from(JSON.stringify(invalid)).toString('base64url'))
      }
      await field(page, label).fill(value)
      await expect(run(page)).toBeDisabled()
      await expect(
        main(page)
          .getByRole('alert')
          .filter({ hasText: /短语|公开医学|敏感|隐私|最多|上限/ })
          .first(),
      ).toBeVisible()
      await lit.clean()
    }
  }
  const group = ['甲', '乙', '丙', '丁', '戊'].map((v) => v.repeat(80)).join('\n')
  lit.secrets.add(group)
  lit.trackWords({ temporary_terms: group.split('\n'), extra_terms: group.split('\n') })
  await field(page, '临时词').fill(group)
  await field(page, '附加词').fill(group)
  await expect(run(page)).toBeDisabled()
  await expect(main(page)).toContainText(/过长|缩短|总长度/)
  expect(lit.seen).toEqual([endpoints.options])
})
