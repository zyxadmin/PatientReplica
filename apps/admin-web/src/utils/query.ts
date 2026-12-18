export function id(value: unknown) {
  return typeof value === 'string' && /^[1-9]\d{0,18}$/.test(value)
}
export function timestamp(value: unknown) {
  return (
    typeof value === 'string' &&
    /(?:Z|[+-]\d\d:\d\d)$/.test(value) &&
    Number.isFinite(Date.parse(value))
  )
}
export function url(path: string, query: Record<string, unknown>) {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value != null && value !== '') params.set(key, String(value))
  }
  return !params.size ? path : path + '?' + params.toString()
}
