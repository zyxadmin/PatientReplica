import { isDeepStrictEqual } from 'node:util'
import type { Locator, Page, Route, Request } from '@playwright/test'
import type { operations } from '../../src/types/generated/openapi'
import { expect, test as auth, type AuthApi } from './auth-api'
import { btn, ok, type S } from './directory-api'

export { expect, btn, ok, type S }
export const entry = '/knowledge/literature'
export const grants = 'GET /api/v1/admin-users/me/permissions'
export const search = 'literature.search'
export const manage = 'literature.manage_diseases'
const origin = 'http://127.0.0.1:5178'
export const endpoints = {
  options: 'GET /api/v1/literature-options',
  count: 'GET /api/v1/literature-counts',
  list: 'GET /api/v1/literature-results',
  diseases: 'GET /api/v1/literature-diseases',
  create: 'POST /api/v1/literature-diseases',
}
const stamp = '2026-12-21T07:12:03Z'
export const source: S['PublicSource'] = {
  id: '9007199254740997',
  name: 'Europe PMC',
  version: 7,
  host: 'www.ebi.ac.uk',
  is_default: true,
  capabilities: {
    languages: ['eng'],
    sources: ['MED'],
    publication_types: ['Systematic Review', 'Meta-Analysis', 'Practice Guideline', 'Guideline'],
    licenses: [],
    page_sizes: [20, 50, 100],
  },
}
export const disease: S['PublicDisease'] = {
  id: '9007199254740995',
  version: 4,
  name_zh: '慢性阻塞性肺疾病',
  name_en: 'Chronic obstructive pulmonary disease',
  aliases: { zh: ['慢阻肺'], en: ['COPD'] },
  keywords: ['chronic obstructive pulmonary disease', 'COPD'],
}
export const other: S['PublicDisease'] = {
  id: '94',
  version: 2,
  name_zh: '心力衰竭',
  name_en: 'Heart failure',
  aliases: { zh: ['心衰'], en: ['HF'] },
  keywords: ['heart failure'],
}
export const defaults: S['SearchOptions'] = { sources: [source], diseases: [disease, other] }
export const detail: S['DiseaseDetail'] = {
  ...disease,
  enabled: true,
  updated_by: null,
  created_at: stamp,
  updated_at: stamp,
}
export const patch = 'PATCH /api/v1/literature-diseases/' + detail.id
export const bySource = { source_id: source.id, source_version: source.version }
export const standard = { ...bySource, disease_id: disease.id, disease_version: disease.version }
export const count: S['SearchCount'] = {
  ...standard,
  hit_count: 63,
  host: source.host,
  queried_at: stamp,
  effective_query:
    '((TITLE_ABS:"chronic obstructive pulmonary disease" OR TITLE_ABS:"COPD") AND OPEN_ACCESS:Y AND IN_EPMC:Y) NOT PUB_TYPE:"Retracted Publication"',
}
export const article: S['Article'] = {
  ...bySource,
  host: source.host,
  platform: 'europe_pmc',
  source: 'MED',
  id: '847521',
  pmid: '847521',
  pmcid: 'PMC7102',
  doi: '10.0000/sample',
  title: 'Pulmonary sample',
  authors: 'Li J, Wu Y',
  journal: 'Example Journal',
  publisher: 'Example Publisher',
  publication_date: '2024-05-03',
  date_precision: 'day',
  language: 'eng',
  publication_types: ['Systematic Review', 'Review'],
  abstract: 'Abstract fixture',
  open_access: true,
  in_epmc: true,
  license: 'cc by-nc',
  license_verified: false,
  retraction_status: 'not_marked',
  landing_url: 'https://europepmc.org/article/MED/847521',
  missing_identifier: false,
}
export const first: S['SearchPage'] = {
  ...count,
  items: [article],
  page_size: 20,
  next_cursor: 'opaque-page-B==',
  cursor_fingerprint: 'a'.repeat(64),
  cursor_repeated: false,
}
export const last: S['SearchPage'] = {
  ...first,
  items: [{ ...article, title: 'Last sample' }],
  next_cursor: null,
  cursor_fingerprint: null,
}
export type Query = operations['list_literature_results']['parameters']['query']
export type Words = { temporary_terms?: string[]; extra_terms?: string[] }
type Reply = (route: Route) => Promise<void>
type Plan = {
  key: string
  reply: Reply
  query?: Query | { page: number; page_size: number }
  body?: S['DiseaseCreate'] | S['DiseasePatch']
  words?: Words
  cursor?: string | null
}
export function validWords(input: string | undefined, expected?: Words) {
  if (!expected) return input === undefined
  if (!input || !/^[A-Za-z0-9_-]{1,3072}$/.test(input)) return false
  try {
    const bytes = Buffer.from(input, 'base64url')
    if (bytes.toString('base64url') !== input) return false
    const raw = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes)
    const parsed: unknown = JSON.parse(raw)
    if (!isDeepStrictEqual(parsed, expected)) return false
    // 词头只有一层对象和字符串数组。遍历完整 JSON 字符串令牌，
    // 数冒号前的键，避免 JSON.parse 静默覆盖重复键（含转义拼写）。
    const keys = [...raw.matchAll(/"(?:[^"\\]|\\.)*"(\s*:)?/g)].filter((token) => token[1])
    return keys.length === Object.keys(expected).length
  } catch {
    return false
  }
}
export function validQuery(url: URL, plan: Plan) {
  const params = new URLSearchParams(url.search)
  if (plan.key === endpoints.list && !params.has('page_size')) params.set('page_size', '20')
  if (plan.key === endpoints.diseases) {
    if (!params.has('page_size')) params.set('page_size', '20')
    if (!params.has('page')) params.set('page', '1')
  }
  const expected = new URLSearchParams()
  for (const [key, value] of Object.entries(plan.query ?? {})) {
    for (const item of Array.isArray(value) ? value : [value]) expected.append(key, String(item))
  }
  if ([endpoints.count, endpoints.list].includes(plan.key)) {
    const hasDisease = params.has('disease_id')
    if (
      hasDisease !== params.has('disease_version') ||
      hasDisease === !!plan.words?.temporary_terms?.length
    )
      return false
    for (const key of ['open_access', 'in_epmc']) {
      if (!params.has(key)) params.set(key, 'true')
      if (!expected.has(key)) expected.set(key, 'true')
    }
  }
  return isDeepStrictEqual([...params].sort(), [...expected].sort())
}
export function validPrivateHeaders(req: Pick<Request, 'method' | 'url' | 'headers'>, plan?: Plan) {
  const url = new URL(req.url())
  const headers = req.headers()
  const key = req.method() + ' ' + url.pathname
  const privateGet =
    url.origin === origin && [endpoints.count, endpoints.list].includes(key) && key === plan?.key
  return (
    validWords(headers['x-literature-terms'], privateGet ? plan?.words : undefined) &&
    headers['x-literature-cursor'] ===
      (privateGet && key === endpoints.list ? (plan?.cursor ?? undefined) : undefined)
  )
}

const isWrite = (item: Plan) =>
  item.key === endpoints.create || item.key.startsWith('PATCH /api/v1/literature-diseases/')
export class Literature {
  private writing = false
  readonly observations: Promise<void>[] = []
  readonly seen: string[] = []
  grantsRead = 0
  readonly queue: Plan[] = []
  permissions = [search]
  readonly leaks = new Set<string>()
  readonly secrets = new Set(['private-server-detail', 'opaque-page-B=='])
  constructor(
    readonly page: Page,
    readonly api: AuthApi,
  ) {}
  plan(item: Plan) {
    if (item.words) this.trackWords(item.words)
    if (item.cursor) this.secrets.add(item.cursor)
    this.queue.push(item)
  }
  options(data = defaults) {
    this.plan({ key: endpoints.options, reply: (r) => ok(r, data) })
  }
  count(data = count, query: Query = standard, words?: Words) {
    this.plan({ key: endpoints.count, query, words, reply: (r) => ok(r, data) })
  }
  list(data = first, cursor?: string | null, query: Query = standard, words?: Words) {
    if (data.next_cursor) this.secrets.add(data.next_cursor)
    this.plan({
      key: endpoints.list,
      query: { ...query, page_size: data.page_size as 20 | 50 | 100 },
      cursor,
      words,
      reply: (r) => ok(r, data),
    })
  }
  diseases(items = [detail], page = 1, total = items.length) {
    this.plan({
      key: endpoints.diseases,
      query: { page, page_size: 20 },
      reply: (r) => ok(r, { items, page, page_size: 20, total } satisfies S['DiseasePage']),
    })
  }
  trackWords(words: Words) {
    for (const group of Object.values(words))
      for (const word of group) {
        this.secrets.add(word)
        this.secrets.add(Buffer.from(word).toString('base64url'))
      }
    this.secrets.add(Buffer.from(JSON.stringify(words)).toString('base64url'))
  }
  inspect(text: string, where: string) {
    if (!text) return
    let decoded = text
    try {
      decoded = decodeURIComponent(text.replaceAll('+', ' '))
    } catch {
      /* 非 URL 文本仍按原值核查 */
    }
    for (const v of this.secrets) {
      if (
        text.includes(v) ||
        decoded.includes(v) ||
        text.includes(encodeURIComponent(v)) ||
        text.includes(JSON.stringify(v).slice(1, -1))
      )
        this.leaks.add(where)
    }
  }
  observe(req: Request, headers = req.headers()) {
    const url = new URL(req.url())
    const key = req.method() + ' ' + url.pathname
    const local = url.origin === origin
    const query = local && (key === endpoints.count || key === endpoints.list)
    const csrf =
      local &&
      (key === 'DELETE /api/v1/sessions/current' || key === endpoints.create || key === patch)
    this.inspect(req.url(), 'URL')
    this.inspect(req.postData() ?? '', '请求体')
    for (const [name, value] of Object.entries(headers)) {
      // 精确请求的专用头在 handle 内另按预期值校验。其余头连同非业务流量统一检查。
      if (name === 'x-literature-terms' && query) continue
      if (name === 'x-literature-cursor' && local && key === endpoints.list) continue
      if (name === 'x-csrf-token' && csrf && value === this.api.identity.csrf_token) continue
      if (name.startsWith('x-literature-')) this.leaks.add('专用头')
      this.inspect(value, '其他请求头')
    }
  }
  async handle(route: Route) {
    const req = route.request()
    const url = new URL(req.url())
    const headers = req.headers()
    const key = req.method() + ' ' + url.pathname
    const business = url.pathname.startsWith('/api/v1/literature-')
    const plan = business ? this.queue.find((p) => p.key === key) : undefined
    const encoded = headers['x-literature-terms']
    if (encoded) this.secrets.add(encoded)
    this.observe(req, headers)
    if (!validPrivateHeaders(req, plan)) this.leaks.add('专用头')
    if (url.origin !== origin) {
      this.leaks.add('跨源请求')
      return route.abort()
    }
    if (this.leaks.size) return route.abort()
    if (key === grants) this.grantsRead++
    if (key === grants)
      return ok(route, {
        is_admin: false,
        permissions: [...this.permissions].sort(),
      } satisfies S['MyPermissions'])
    if (!business) return route.fallback()
    this.seen.push(key)
    if (!plan) {
      this.leaks.add('未约定的业务请求')
      return route.abort()
    }
    const index = this.queue.indexOf(plan)
    // 写入结果未确定前不可消费新快照。完成后列表与选项可任意顺序并行读取。
    if (this.writing || this.queue.slice(0, index).some(isWrite)) {
      this.leaks.add('写入未完成就读取')
      return route.abort()
    }
    this.queue.splice(index, 1)
    const write = req.method() !== 'GET'
    const exact =
      validQuery(url, plan) &&
      !headers.authorization &&
      !Object.keys(headers).some((k) => k.startsWith('x-ods-')) &&
      headers['x-csrf-token'] === (write ? this.api.identity.csrf_token : undefined) &&
      (write
        ? headers['content-type']?.startsWith('application/json') &&
          isDeepStrictEqual(req.postDataJSON(), plan.body)
        : req.postData() === null)
    if (!exact || this.leaks.size) {
      this.leaks.add('请求不匹配')
      return route.abort()
    }
    if (!isWrite(plan)) return plan.reply(route)
    this.writing = true
    try {
      await plan.reply(route)
    } finally {
      this.writing = false
    }
  }
  async clean() {
    await Promise.all(this.observations)
    const memory = await this.page.evaluate(() =>
      JSON.stringify([
        location.href,
        history.state,
        localStorage,
        sessionStorage,
        document.cookie,
        window.name,
      ]),
    )
    this.inspect(memory, '路由或存储')
    expect([...this.leaks]).toEqual([])
  }
  async open(path = entry) {
    await this.page.goto(path)
    const heading = this.page
      .getByRole('heading', { name: /^文献检索$|^页面不存在$|^暂无访问权限$/ })
      .first()
    await expect(heading).toBeVisible()
    expect(await heading.innerText()).toBe('文献检索')
    await expect(this.page).toHaveURL(entry)
    await expect(this.page).toHaveTitle('文献检索 · PatientReplica')
  }
  async ready(data = defaults) {
    this.options(data)
    await this.open()
    await visibleRecipient(this.page, data.sources[0]!)
  }
}
export const test = auth.extend<{ lit: Literature }>({
  lit: [
    async ({ api, page, context }, use, info) => {
      api.signedIn = true
      const lit = new Literature(page, api)
      lit.secrets.add(api.identity.csrf_token)
      page.on('console', (msg) => lit.inspect(msg.text(), '控制台'))
      page.on('pageerror', (err) => lit.inspect(err.message, '异常'))
      await context.route(
        (url) => /^https?:$/.test(url.protocol) && url.origin !== origin,
        (route) => {
          lit.leaks.add('外部窗口')
          return route.abort()
        },
      )
      context.on('request', (req) => {
        lit.observe(req)
        lit.observations.push(req.allHeaders().then((headers) => lit.observe(req, headers)))
      })
      await page.route(
        (url) =>
          url.pathname.startsWith('/api/') ||
          (/^https?:$/.test(url.protocol) && url.origin !== origin),
        (r) => lit.handle(r),
      )
      await use(lit)
      if (info.status === 'passed') {
        expect(lit.queue.map((p) => p.key)).toEqual([])
        await lit.clean()
      }
    },
    { auto: true },
  ],
})
export const main = (page: Page) => page.getByRole('main')
export const run = (page: Page) => btn(main(page), '查询数量')
export const show = (page: Page) => btn(main(page), '查看列表')
export const results = (page: Page) => main(page).getByRole('region', { name: '检索结果' })
export const field = (page: Page, name: string) => main(page).getByLabel(name, { exact: true })
export const more = (page: Page) => btn(main(page), '更多条件')
export async function visibleRecipient(page: Page, target: S['PublicSource']) {
  const receiver = main(page).getByRole('group', { name: '接收方', exact: true })
  const notice = main(page).getByRole('note', { name: '外发提醒', exact: true })
  await expect(receiver).toBeVisible()
  await expect(receiver.getByText(target.host, { exact: true })).toBeVisible()
  await expect(receiver).toContainText(target.host, { useInnerText: true })
  if (!target.is_default)
    await expect(receiver).toContainText(/非默认|自定义地址/, { useInnerText: true })
  await expect(notice).toBeVisible()
  for (const pattern of [
    /禁止.{0,15}患者|请勿.{0,15}患者/,
    /业务资料|业务数据/,
    /记录.{0,8}查询|保存.{0,8}检索/,
  ]) {
    await expect(notice).toContainText(pattern, { useInnerText: true })
  }
}
export async function visibleWords(scope: Locator, words: string[]) {
  const group = scope.getByRole('group', { name: '实际外发词', exact: true })
  await expect(group).toBeVisible()
  const tags = group.getByRole('listitem')
  await expect(tags).toHaveText(words, { useInnerText: true })
  for (const tag of await tags.all()) await expect(tag).toBeVisible()
}
export async function choose(page: Page, term = '慢阻肺', target = disease) {
  const select = main(page).getByRole('combobox', { name: '病种', exact: true })
  await select.fill(term)
  await page.getByRole('option', { name: new RegExp(target.name_zh) }).click()
  await visibleWords(main(page), target.keywords)
}
export async function submitted(lit: Literature) {
  const page = lit.page
  await lit.ready()
  await choose(page)
  lit.count()
  await run(page).click()
  await expect(results(page)).toContainText('63')
  await expect(show(page)).toBeEnabled()
  expect(lit.seen).toEqual([endpoints.options, endpoints.count])
}
export async function opened(lit: Literature, data = first) {
  await submitted(lit)
  lit.list(data)
  await show(lit.page).click()
  await expect(results(lit.page)).toContainText(data.items[0]!.title!)
  expect(lit.seen).toEqual([endpoints.options, endpoints.count, endpoints.list])
}
