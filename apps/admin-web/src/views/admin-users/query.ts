import { midnight } from '@/utils/localTime'
export { formatTime } from '@/utils/localTime'
import type { AdminQuery } from '@/api/adminUsers'
export function emptyFilters() {
  return {
    username: '',
    real_name: '',
    phone: '',
    email: '',
    status: '',
    created_by: '',
    start: '',
    end: '',
  }
}
type Filters = ReturnType<typeof emptyFilters>
export function validate(filters: Filters) {
  const phone = filters.phone.trim(),
    email = filters.email.trim()
  if (phone && !/^1[3-9]\d{9}$/.test(phone)) return '请输入完整的 11 位手机号'
  if (email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) return '请输入完整的邮箱地址'
  if (filters.start && filters.end && filters.start > filters.end) return '开始日期不能晚于结束日期'
  return ''
}
export function toQuery(filters: Filters): AdminQuery {
  return {
    username: filters.username.trim(),
    real_name: filters.real_name.trim(),
    phone: filters.phone.trim(),
    email: filters.email.trim(),
    status: filters.status === '' ? undefined : Number(filters.status),
    created_by: filters.created_by,
    created_at_start: midnight(filters.start),
    created_at_end: midnight(filters.end, true),
  }
}
