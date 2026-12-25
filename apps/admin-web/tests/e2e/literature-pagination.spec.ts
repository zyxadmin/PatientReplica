import type { Page, Route } from '@playwright/test'
import { failure } from './auth-api'
import {
  test,
  expect,
  btn,
  main,
  run,
  show,
  results,
  field,
  more,
  opened,
  submitted,
  choose,
  first,
  last,
  article,
  count,
  standard,
  endpoints,
  ok,
  other,
  bySource,
  type S,
} from './literature-search-api'

const second: S['SearchPage'] = {
  ...first,
  items: [{ ...article, title: 'Second sample' }],
  next_cursor: 'opaque-page-C==',
  cursor_fingerprint: 'b'.repeat(64),
}
const next = (page: Page) => btn(results(page), '下一页')
const prev = (page: Page) => btn(results(page), '上一页')

test('首页无凭据，回看使用对应起始凭据，每次只取一页，最新总数不累加', async ({ page, lit }) => {
  await opened(lit)
  await expect(prev(page)).toBeDisabled()
  lit.list(second, first.next_cursor)
  await next(page).click()
  await expect(results(page)).toContainText('Second sample')
  await expect(results(page)).not.toContainText('Pulmonary sample')
  lit.list({ ...last, hit_count: 58 }, second.next_cursor)
  await next(page).click()
  await expect(results(page)).toContainText('Last sample')
  await expect(next(page)).toBeDisabled()
  await expect(results(page).getByRole('status')).toContainText(/63.*58|58.*63/)
  await expect(btn(results(page), '重新查询')).toBeEnabled()
  lit.list(second, first.next_cursor)
  await prev(page).click()
  await expect(results(page)).toContainText('Second sample')
  lit.list()
  await prev(page).click()
  await expect(results(page)).toContainText('Pulmonary sample')
  await expect(prev(page)).toBeDisabled()
  expect(lit.seen.filter((k) => k === endpoints.list)).toHaveLength(5)
})
test('更换容量从首页重新查询，清除历史起点，首屏不重用旧凭据', async ({ page, lit }) => {
  await opened(lit)
  lit.list(second, first.next_cursor)
  await next(page).click()
  await expect(results(page)).toContainText('Second sample')
  for (const size of [50, 100, 20] as const) {
    lit.list({ ...first, page_size: size, items: [{ ...article, title: 'Capacity ' + size }] })
    await results(page).getByRole('combobox', { name: '每页条数' }).click()
    await page.getByRole('option', { name: new RegExp('^' + size + '( 条.*)?$') }).click()
    await expect(results(page)).toContainText('Capacity ' + size)
    await expect(prev(page)).toBeDisabled()
  }
  expect(lit.seen.filter((k) => k === endpoints.list)).toHaveLength(5)
})
test('空页停止，不把非零总数改写成零', async ({ page, lit }) => {
  await opened(lit)
  lit.list({ ...last, items: [] }, first.next_cursor)
  await next(page).click()
  await expect(results(page)).toContainText(/本页暂无|本页为空/)
  await expect(results(page)).toContainText('63')
  await expect(next(page)).toBeDisabled()
  await expect(results(page)).not.toContainText('Pulmonary sample')
})
for (const immediate of [true, false]) {
  test(
    immediate ? '服务端标明重复时停翻并提示' : '密文变化但指纹跨页循环时停翻并提示',
    async ({ page, lit }) => {
      await opened(lit)
      if (!immediate) {
        lit.list(second, first.next_cursor)
        await next(page).click()
        await expect(results(page)).toContainText('Second sample')
      }
      lit.list(
        immediate
          ? { ...last, cursor_repeated: true }
          : {
              ...last,
              next_cursor: 'different-envelope==',
              cursor_fingerprint: first.cursor_fingerprint,
            },
        immediate ? first.next_cursor : second.next_cursor,
      )
      await next(page).click()
      await expect(results(page).getByRole('alert')).toContainText(/重复|循环/)
      await expect(next(page)).toBeDisabled()
      await expect(btn(results(page), '重新查询')).toBeEnabled()
      expect(lit.seen.filter((k) => k === endpoints.list)).toHaveLength(immediate ? 2 : 3)
    },
  )
}
test('失效凭据明确告知，从首页手动重查，旧凭据和历史不可继续使用', async ({ page, lit }) => {
  await opened(lit)
  lit.list(second, first.next_cursor)
  await next(page).click()
  await expect(results(page)).toContainText('Second sample')
  lit.plan({
    key: endpoints.list,
    query: { ...standard, page_size: 20 },
    cursor: second.next_cursor,
    reply: (r) => failure(r, 409, 'CURSOR_INVALID'),
  })
  await next(page).click()
  await expect(main(page).getByRole('alert')).toContainText(/分页.*失效.*首页/)
  expect(lit.seen.filter((k) => k === endpoints.list)).toHaveLength(3)
  lit.list()
  await btn(main(page), '从首页重查').click()
  await expect(results(page)).toContainText('Pulmonary sample')
  await expect(prev(page)).toBeDisabled()
})
function signal() {
  let resolve!: () => void
  const promise = new Promise<void>((done) => {
    resolve = done
  })
  return { resolve, promise }
}
function delayed(data: S['SearchCount']) {
  const start = signal()
  const release = signal()
  const done = signal()
  return {
    start,
    release,
    done,
    reply: async (r: Route) => {
      start.resolve()
      await release.promise
      try {
        await ok(r, data)
      } finally {
        done.resolve()
      }
    },
  }
}
for (const stage of ['计数', '列表', '翻页']) {
  test(stage + '挂起时修改条件，旧返回或取消均不复活旧页，不重复提交', async ({ page, lit }) => {
    if (stage === '翻页') await opened(lit)
    else if (stage === '列表') await submitted(lit)
    else {
      await lit.ready()
      await choose(page)
    }
    if (stage !== '计数') lit.secrets.add(second.next_cursor!)
    const waiting = delayed(stage === '计数' ? count : second)
    const list = stage !== '计数'
    lit.plan({
      key: list ? endpoints.list : endpoints.count,
      query: list ? { ...standard, page_size: 20 } : standard,
      cursor: stage === '翻页' ? first.next_cursor : null,
      reply: waiting.reply,
    })
    const submit = stage === '计数' ? run(page) : stage === '列表' ? show(page) : next(page)
    try {
      await submit.evaluate((el) => {
        ;(el as HTMLElement).click()
        ;(el as HTMLElement).click()
      })
      await waiting.start.promise
      await choose(page, '心衰', other)
      await expect(results(page)).toBeHidden()
      const query = { ...bySource, disease_id: other.id, disease_version: other.version }
      lit.count(
        {
          ...count,
          ...query,
          hit_count: 17,
          effective_query:
            '((TITLE_ABS:"heart failure") AND OPEN_ACCESS:Y AND IN_EPMC:Y) NOT PUB_TYPE:"Retracted Publication"',
        },
        query,
      )
      await run(page).click()
      await expect(results(page)).toContainText('17')
    } finally {
      waiting.release.resolve()
    }
    await waiting.done.promise
    await page.evaluate(
      () =>
        new Promise<void>((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
        ),
    )
    await expect(results(page)).toContainText('17')
    await expect(main(page)).not.toContainText(/Second sample|Pulmonary sample|63 条/)
    await expect(next(page)).toHaveCount(0)
    expect(lit.seen.filter((k) => k === endpoints.count)).toHaveLength(2)
  })
}
for (const name of [
  '起始年份',
  '附加词',
  '开放获取',
  'Europe PMC 站内全文',
  'MED',
  'Meta-Analysis',
  '英文',
  '临时词模式',
]) {
  test('修改' + name + '立即清除已有结果，不自动计数', async ({ page, lit }) => {
    await opened(lit)
    await more(page).click()
    if (name === '附加词') lit.trackWords({ extra_terms: ['oxygen'] })
    if (['起始年份', '附加词'].includes(name))
      await field(page, name).fill(name === '附加词' ? 'oxygen' : '2020')
    else await field(page, name).click()
    await expect(results(page)).toBeHidden()
    await expect(main(page)).not.toContainText('Pulmonary sample')
    expect(lit.seen).toHaveLength(3)
  })
}
