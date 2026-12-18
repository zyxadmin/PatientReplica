export function midnight(date: string, next = false) {
  if (!date) return
  const local = new Date(date + 'T00:00:00')
  // 按日历加一天，兼容本地夏令时切换。
  if (next) local.setDate(local.getDate() + 1)
  return local.toISOString()
}
const dateTime = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hour12: false,
})
export function formatTime(iso: string) {
  return dateTime.format(new Date(iso)).replaceAll('/', '-')
}
