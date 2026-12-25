import type { Disease, Mutation, Patch } from '@/api/literature'
import { lines, normalize, phraseError } from './filters'

export function draftOf(row?: Disease) {
  return {
    zh: row?.name_zh ?? '',
    en: row?.name_en ?? '',
    aliasesZh: row?.aliases.zh?.join('\n') ?? '',
    aliasesEn: row?.aliases.en?.join('\n') ?? '',
    keywords: row?.keywords.join('\n') ?? '',
  }
}
type Draft = ReturnType<typeof draftOf>
export function problem(d: Draft) {
  if (!normalize(d.zh)) return '请填写中文名'
  if (
    [...normalize(d.zh)].length > 100 ||
    [...normalize(d.en)].length > 255 ||
    /\p{C}/u.test(d.zh + d.en)
  )
    return '请检查名称，中文名最多 100 字，英文名最多 255 字'
  for (const value of [d.aliasesZh, d.aliasesEn]) {
    const names = lines(value)
    if (
      names.length > 20 ||
      names.some((n) => [...n].length > 80) ||
      /\p{C}/u.test(value.replace(/\r?\n/g, ''))
    )
      return '每组别名最多 20 条，每条最多 80 字，不含控制字符'
  }
  if (!lines(d.keywords).length) return '请填写至少一个检索词'
  return phraseError(d.keywords, '检索词', 20)
}
function equal(left: string[], right: string[] = []) {
  return left.length === right.length && left.every((s, i) => s === right[i])
}
export function mutation(d: Draft, original?: Disease): Mutation | undefined {
  const name_zh = normalize(d.zh),
    name_en = normalize(d.en) || null,
    keywords = lines(d.keywords)
  const zh = lines(d.aliasesZh),
    en = lines(d.aliasesEn)
  if (!original) return { body: { name_zh, name_en, keywords, aliases: { zh, en }, enabled: true } }
  const body: Patch = { version: original.version }
  if (original.name_en !== name_en) body.name_en = name_en
  if (original.name_zh !== name_zh) body.name_zh = name_zh
  if (!equal(keywords, original.keywords)) body.keywords = keywords
  if (!equal(zh, original.aliases.zh)) body.aliases = { zh }
  if (!equal(en, original.aliases.en)) body.aliases = { ...body.aliases, en }
  if (Object.keys(body).length === 1) return
  return { original, body }
}

export function matches(row: Disease, { body }: Mutation) {
  return (
    (body.enabled === undefined || body.enabled === row.enabled) &&
    (body.name_zh === undefined || body.name_zh === row.name_zh) &&
    (body.name_en === undefined || body.name_en === row.name_en) &&
    (!body.keywords || equal(body.keywords, row.keywords)) &&
    (!body.aliases?.zh || equal(body.aliases.zh, row.aliases.zh)) &&
    (!body.aliases?.en || equal(body.aliases.en, row.aliases.en))
  )
}
