import type { components, operations, paths } from '@/types/generated/openapi'
import { id, timestamp } from '@/utils/query'
import { isRecord, request, RequestError } from '@/utils/request'

type S = components['schemas']
export type Disease = S['DiseaseDetail']
export type Create = S['DiseaseCreate']
export type Patch = S['DiseasePatch']
export type Condition = operations['count_literature']['parameters']['query']
export type Size = NonNullable<
  operations['list_literature_results']['parameters']['query']['page_size']
>
export type Options = S['SearchOptions']
export type Source = S['PublicSource']
export type Selection = S['PublicDisease']
export type Count = S['SearchCount']
export type Results = S['SearchPage']
export type Article = S['Article']
export type Submission = { query: Condition; host: string; terms?: string }
export const types = [
  'Systematic Review',
  'Meta-Analysis',
  'Practice Guideline',
  'Guideline',
] as const satisfies Condition['publication_types']
const diseases = '/api/v1/literature-diseases' satisfies keyof paths
const options = '/api/v1/literature-options' satisfies keyof paths
const counts = '/api/v1/literature-counts' satisfies keyof paths
const results = '/api/v1/literature-results' satisfies keyof paths

const text = (x: unknown): x is string => typeof x === 'string' && !!x.trim()
const nullable = (x: unknown) => x === null || text(x)
const strings = (x: unknown): x is string[] => Array.isArray(x) && x.every(text)
const natural = (x: unknown): x is number =>
  typeof x === 'number' && Number.isSafeInteger(x) && x >= 0
const version = (x: unknown) => natural(x) && x > 0 && x <= 2147483647
function dataOf(value: unknown) {
  if (
    isRecord(value) &&
    value.code === 'SUCCESS' &&
    typeof value.message === 'string' &&
    isRecord(value.data)
  )
    return value.data
}
function validSelection(row: unknown) {
  return (
    isRecord(row) &&
    id(row.id) &&
    version(row.version) &&
    text(row.name_zh) &&
    nullable(row.name_en) &&
    isRecord(row.aliases) &&
    strings(row.aliases.zh) &&
    strings(row.aliases.en) &&
    strings(row.keywords) &&
    row.keywords.length > 0 &&
    row.keywords.length <= 20
  )
}
function validDisease(row: unknown) {
  return (
    isRecord(row) &&
    validSelection(row) &&
    typeof row.enabled === 'boolean' &&
    timestamp(row.created_at) &&
    timestamp(row.updated_at) &&
    nullable(row.updated_by)
  )
}
function validSource(row: unknown) {
  if (
    !isRecord(row) ||
    !id(row.id) ||
    !version(row.version) ||
    !text(row.name) ||
    typeof row.is_default !== 'boolean' ||
    !text(row.host) ||
    !/^[a-z0-9.-]+$/i.test(row.host) ||
    !isRecord(row.capabilities)
  )
    return false
  const c = row.capabilities
  return (
    strings(c.languages) &&
    strings(c.sources) &&
    strings(c.licenses) &&
    strings(c.publication_types) &&
    Array.isArray(c.page_sizes) &&
    c.page_sizes.includes(20) &&
    c.page_sizes.every((size) => [20, 50, 100].includes(size))
  )
}
export async function loadOptions(signal: AbortSignal) {
  const res = await request.get(
    options,
    (v): v is S['Success_SearchOptions_'] => {
      const data = dataOf(v)
      return (
        !!data &&
        Array.isArray(data.diseases) &&
        data.diseases.every(validSelection) &&
        Array.isArray(data.sources) &&
        data.sources.every(validSource)
      )
    },
    signal,
  )
  return res.data
}

export async function listDiseases(page: number, signal: AbortSignal) {
  const res = await request.get(
    diseases + '?page=' + page + '&page_size=20',
    (v): v is S['Success_DiseasePage_'] => {
      const data = dataOf(v)
      return (
        !!data &&
        data.page === page &&
        data.page_size === 20 &&
        natural(data.total) &&
        Array.isArray(data.items) &&
        data.items.length <= Math.min(20, data.total) &&
        data.items.every(validDisease)
      )
    },
    signal,
  )
  return res.data
}

export type Mutation = { original: Disease; body: Patch } | { original?: undefined; body: Create }
export async function saveDisease(change: Mutation, csrf: string, signal: AbortSignal) {
  const row = change.original
  const res = await request.json(
    {
      method: row ? 'patch' : 'post',
      path: row ? diseases + '/' + row.id : diseases,
      body: change.body,
      csrf,
      signal,
    },
    row ? 200 : 201,
    (v): v is S['Success_DiseaseDetail_'] => {
      const data = dataOf(v)
      return (
        !!data &&
        validDisease(data) &&
        (!row ||
          (data.id === row.id &&
            typeof data.version === 'number' &&
            data.version >= row.version)) &&
        (change.body.enabled === undefined || data.enabled === change.body.enabled)
      )
    },
  )
  return res.data
}

export function encodeTerms(temporary: string[], extra: string[]) {
  if (!temporary.length && !extra.length) return
  const body = {
    ...(temporary.length ? { temporary_terms: temporary } : {}),
    ...(extra.length ? { extra_terms: extra } : {}),
  }
  const bytes = new TextEncoder().encode(JSON.stringify(body))
  if (bytes.length > 2304) throw new RequestError('检索词总长度过长，请缩短后重试', 'INVALID_QUERY')
  return btoa(String.fromCharCode(...bytes))
    .replaceAll('+', '-')
    .replaceAll('/', '_')
    .replace(/=+$/, '')
}

function sameSource(row: Record<string, unknown>, input: Submission) {
  return (
    row.source_id === input.query.source_id &&
    row.source_version === input.query.source_version &&
    row.host === input.host
  )
}
function validArticle(row: unknown, input: Submission) {
  if (
    !isRecord(row) ||
    !sameSource(row, input) ||
    row.platform !== 'europe_pmc' ||
    row.license_verified !== false ||
    !strings(row.publication_types) ||
    !['year', 'month', 'day', 'unknown'].includes(String(row.date_precision)) ||
    !['unknown', 'not_marked'].includes(String(row.retraction_status)) ||
    row.missing_identifier !== !(row.source && row.id)
  )
    return false
  if (
    row.publication_types.some(
      (t) => t.trim().replace(/\s+/g, ' ').toLowerCase() === 'retracted publication',
    )
  ) {
    throw new RequestError('来源包含已撤稿记录，请重新查询', 'RETRACTION_CONFLICT')
  }
  const url = row.landing_url
  if (
    url !== null &&
    (row.source !== 'MED' || !id(row.id) || url !== 'https://europepmc.org/article/MED/' + row.id)
  )
    return false
  return (
    [
      'source',
      'id',
      'pmid',
      'pmcid',
      'doi',
      'title',
      'authors',
      'journal',
      'publisher',
      'publication_date',
      'language',
      'abstract',
      'license',
    ].every((key) => nullable(row[key])) &&
    [row.open_access, row.in_epmc].every((x) => x === null || typeof x === 'boolean')
  )
}

function validCount(row: Record<string, unknown>, input: Submission) {
  return (
    sameSource(row, input) &&
    row.disease_id === (input.query.disease_id ?? null) &&
    row.disease_version === (input.query.disease_version ?? null) &&
    natural(row.hit_count) &&
    timestamp(row.queried_at) &&
    text(row.effective_query)
  )
}

function validPage(row: Record<string, unknown>, input: Submission, size: Size) {
  if (
    !validCount(row, input) ||
    row.page_size !== size ||
    !Array.isArray(row.items) ||
    !natural(row.hit_count) ||
    row.items.length > Math.min(size, row.hit_count) ||
    typeof row.cursor_repeated !== 'boolean'
  )
    return false
  const next = row.next_cursor,
    mark = row.cursor_fingerprint
  if (
    next === null
      ? mark !== null
      : !text(next) ||
        next.length > 4096 ||
        !/^[a-zA-Z0-9_-]+=*$/.test(next) ||
        !text(mark) ||
        !/^[a-f0-9]{64}$/.test(mark) ||
        row.cursor_repeated
  )
    return false
  return row.items.every((a) => validArticle(a, input))
}

// 错误正文可能含上游原文，仅接收约定的字段标签与固定原因。
function termFailure(error: RequestError, body: unknown) {
  if (
    error.status !== 422 ||
    error.code !== 'SEARCH_INVALID' ||
    !isRecord(body) ||
    !text(body.message)
  )
    return error
  const matched =
    /^(临时词|附加词)校验失败，(每组限 1 至 5 条|请使用短语数组，每组限 1 至 5 条|每条最多 80 个字符|短语不能为空|每条须为文本|仅接受公开医学短语，请移除个人信息、病历内容、控制字符或查询语法)$/.exec(
      body.message,
    )
  return matched
    ? new RequestError(
        matched[1] + '校验失败，' + matched[2],
        'INVALID_TERMS',
        422,
        error.requestId,
      )
    : error
}
function searchRequest(input: Submission, signal: AbortSignal, size?: Size, cursor?: string) {
  const q = new URLSearchParams()
  for (const [key, value] of Object.entries(input.query)) {
    if (value != null)
      for (const item of Array.isArray(value) ? value : [value]) q.append(key, String(item))
  }
  if (size) q.set('page_size', String(size))
  return {
    method: 'get' as const,
    path: (size ? results : counts) + '?' + q,
    signal,
    timeout: 25000,
    mapFailure: termFailure,
    literature: { 'X-Literature-Terms': input.terms, 'X-Literature-Cursor': cursor },
  }
}
export async function getCount(input: Submission, signal: AbortSignal) {
  const res = await request.json(
    searchRequest(input, signal),
    200,
    (v): v is S['Success_SearchCount_'] => {
      const data = dataOf(v)
      return !!data && validCount(data, input)
    },
  )
  return res.data
}
export async function getResults(
  input: Submission,
  signal: AbortSignal,
  size: Size,
  cursor?: string,
) {
  const res = await request.json(
    searchRequest(input, signal, size, cursor),
    200,
    (v): v is S['Success_SearchPage_'] => {
      const data = dataOf(v)
      return !!data && validPage(data, input, size)
    },
  )
  return res.data
}
