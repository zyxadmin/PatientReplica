import type { Schema } from '@/api/ods'
function indexOfColumn(letters: string) {
  let n = 0
  for (const c of letters) n = n * 26 + c.charCodeAt(0) - 64
  return n
}
// 合并区域始终是原表坐标。裁剪可见列时保留锚点和原合并区域身份。
export function groupsFor(
  data: Pick<Schema['RecordPage'], 'headers' | 'header_merges' | 'columns'>,
) {
  const spans = data.header_merges
    .flatMap((value) => {
      const match = /^([A-Z]+)1:([A-Z]+)1$/.exec(value.toUpperCase())
      if (!match) return []
      return [{ start: indexOfColumn(match[1]!), end: indexOfColumn(match[2]!) }]
    })
    .sort((a, b) => a.start - b.start)
  let j = 0
  const groups: { key: number; title: string; span: number }[] = []
  for (const col of data.columns) {
    const n = col.column_no
    while (spans[j] && spans[j]!.end < n) j++
    const span = spans[j]
    const key = span && span.start <= n ? span.start : n
    const last = groups.at(-1)
    if (last?.key === key) last.span++
    else
      groups.push({ key, title: data.headers[0]?.[key - 1] ?? col.category ?? '未分类', span: 1 })
  }
  return groups
}
export const windowSize = 32
export function columnWindow(width: number, target = 1) {
  if (width <= windowSize) return []
  const start = Math.floor((Math.min(target, width) - 1) / windowSize) * windowSize
  return Array.from({ length: Math.min(windowSize, width - start) }, (_, i) => start + i + 1)
}
