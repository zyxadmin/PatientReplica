import {
  encodeTerms,
  type Submission,
  type Selection,
  type Source,
  type types,
} from '@/api/literature'

export function emptyFilters() {
  return {
    disease: '',
    temporary: false,
    terms: '',
    extra: '',
    from: '',
    to: '',
    english: false,
    med: false,
    open: true,
    full: true,
    publications: [] as (typeof types)[number][],
  }
}
export type Filters = ReturnType<typeof emptyFilters>
export const normalize = (value: string) => value.normalize('NFKC').trim().replace(/\s+/g, ' ')
export function lines(value: string) {
  const seen = new Set<string>()
  return value
    .split(/\r?\n/)
    .map(normalize)
    .filter((word) => {
      const key = word.toLowerCase()
      if (!key || seen.has(key)) return false
      seen.add(key)
      return true
    })
}

// 客户端拦截明显的语法与隐私模式，服务端仍逐条复核。
const privateText = [
  /病[历案人]|患者|患儿|姓名|身份证|主诉|现病史|手机号|自述|(?:门诊|住院|就诊|医保卡|诊疗卡|健康卡)(?:编?号|编码|ID)/i,
  /\p{Nd}+岁|入院[一二三四五六七八九十\p{Nd}]+天/u,
  /\b(?:mrn|patient[ -]?id|medical[ -]?record[ -]?(?:no|number|id))(?=\b|[a-z]*\p{Nd})/iu,
  /\b(?:patient|case|(?:medical[ -]?)?record|hospital|chart|admission)[ -]?(?:identifier|id|number|no)(?:\b|\p{Nd})/iu,
  /\b(?:phone|tel|mobile)[ -]?\p{Nd}|\bpatient (?:reports|presents|has|was|is)\b|\p{Nd}+[ -]year[ -]old\b/iu,
  /\bdiagnosed with .+ (?:yesterday|today|last week)\b/i,
]
export function phraseError(value: string, label: string, max = 5) {
  const issue = validatePhrases(value, label, max)
  return issue ? issue + '，该组不会发送' : ''
}

export function preview(value: string, max = 5) {
  return phraseError(value, '', max) ? [] : lines(value)
}

function validatePhrases(value: string, label: string, max: number) {
  const words = lines(value)
  if (words.length > max) return label + '每组最多 ' + max + ' 条短语'
  if (words.some((w) => [...w].length > 80)) return label + '每条最多 80 个字符'
  if (
    /[\p{C}]/u.test(value.replace(/\r?\n/g, '')) ||
    words.some(
      (w) =>
        !/\p{L}/u.test(w) ||
        /[^\p{L}\p{N} +'-]/u.test(w) ||
        w.split(' ').length > 10 ||
        (w.match(/\p{Nd}/gu)?.length ?? 0) >= 7 ||
        /\b(AND|OR|NOT|NEAR|PROX)\b/i.test(w) ||
        privateText.some((pattern) => pattern.test(w)),
    )
  ) {
    return label + '仅接受公开医学短语，请移除敏感信息、病历内容或查询语法'
  }
  return ''
}

export function prepare(
  f: Filters,
  source?: Source,
  disease?: Selection,
): { issue?: string; input?: Submission } {
  const issue = (f.temporary && phraseError(f.terms, '临时词')) || phraseError(f.extra, '附加词')
  if (issue) return { issue }
  if (
    (f.from || f.to) &&
    (!/^[1-9]\d{3}$/.test(f.from) || !/^[1-9]\d{3}$/.test(f.to) || f.from > f.to)
  ) {
    return { issue: '请同时填写四位起止年份，起始年份不能晚于结束年份' }
  }
  const temporary = f.temporary ? lines(f.terms) : []
  if (!source || (f.temporary ? !temporary.length : !disease)) return {}
  let terms: string | undefined
  try {
    terms = encodeTerms(temporary, lines(f.extra))
  } catch {
    return { issue: '检索词总长度过长，请缩短后重试' }
  }
  const query: Submission['query'] = {
    source_id: source.id,
    source_version: source.version,
    open_access: f.open,
    in_epmc: f.full,
  }
  if (!f.temporary && disease) {
    query.disease_id = disease.id
    query.disease_version = disease.version
  }
  if (f.from) {
    query.year_from = Number(f.from)
    query.year_to = Number(f.to)
  }
  if (f.english) query.languages = ['eng']
  if (f.med) query.sources = ['MED']
  if (f.publications.length) query.publication_types = [...f.publications]
  return { input: { query, host: source.host, terms } }
}
