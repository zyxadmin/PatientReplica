import type { Definition, LogFilters } from '@/api/operationLogs'
import { midnight } from '@/utils/localTime'

export function emptyFilters() {
  return {
    operator_id: '',
    module: '',
    action: '',
    success: '' as '' | 'true' | 'false',
    start: '',
    end: '',
  }
}
export function toFilters(draft: ReturnType<typeof emptyFilters>): LogFilters {
  return {
    operator_id: draft.operator_id || undefined,
    module: draft.module || undefined,
    action: draft.action || undefined,
    success: draft.success === '' ? undefined : draft.success === 'true',
    created_at_start: midnight(draft.start),
    created_at_end: midnight(draft.end, true),
  }
}
function fallback(label: string, code: string) {
  return /^[a-zA-Z0-9_.-]{1,64}$/.test(code) ? label + '（' + code + '）' : label
}
export function labels(defs: Definition[]) {
  const modules = new Map(defs.map((d) => [d.module, d.module_name]))
  const actions = new Map(defs.map((d) => [d.action, d.name]))
  return {
    modules,
    module: (key: string) => modules.get(key) ?? fallback('未知模块', key),
    action: (key: string) => actions.get(key) ?? fallback('未知操作', key),
  }
}
