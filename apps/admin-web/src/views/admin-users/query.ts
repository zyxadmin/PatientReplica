import { midnight } from '@/utils/localTime'
export { formatTime } from '@/utils/localTime'
import type { AdminQuery } from '@/api/adminUsers'
export function emptyFilters() {
  return {
    department_id: '',
    role_id: '',
    username: '',
    real_name: '',
    phone: '',
    email: '',
    status: '',
    identity: '',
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
    department_id: filters.department_id || undefined,
    role_id: filters.role_id || undefined,
    username: filters.username.trim(),
    real_name: filters.real_name.trim(),
    phone: filters.phone.trim(),
    email: filters.email.trim(),
    is_admin: filters.identity === '' ? undefined : filters.identity === 'admin',
    status: filters.status === '' ? undefined : Number(filters.status),
    created_by: filters.created_by,
    created_at_start: midnight(filters.start),
    created_at_end: midnight(filters.end, true),
  }
}
