import type {
  InstitutionCreate,
  InstitutionDetail,
  InstitutionUpdate,
  InstitutionRow,
} from '@/api/medicalInstitutions'
import { RequestError } from '@/utils/request'

export const types = {
  1: '综合医院',
  2: '专科医院',
  3: '中医医院',
  4: '社区卫生服务中心',
  5: '乡镇卫生院',
  6: '体检中心',
  7: '诊所',
  8: '医学检验机构',
  99: '其他',
} satisfies Record<InstitutionRow['institution_type'], string>
export const grades = {
  1: '三级甲等',
  2: '三级乙等',
  3: '三级丙等',
  4: '二级甲等',
  5: '二级乙等',
  6: '二级丙等',
  7: '一级甲等',
  8: '一级乙等',
  9: '一级丙等',
  10: '未定级',
} satisfies Record<NonNullable<InstitutionRow['hospital_grade']>, string>
export function grade(value: InstitutionRow['hospital_grade']) {
  return value == null ? '—' : (grades[value] ?? '未知')
}
export function locationOf({ province, city }: Pick<InstitutionRow, 'province' | 'city'>) {
  return [...new Set([province, city].filter(Boolean))].join(' · ') || '—'
}
const beijing = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hourCycle: 'h23',
})
export function formatTime(value: string) {
  return beijing.format(new Date(value)).replaceAll('/', '-')
}

export function draftOf(detail?: InstitutionDetail) {
  return {
    institution_name: detail?.institution_name ?? '',
    institution_type: detail?.institution_type,
    hospital_grade: detail?.hospital_grade ?? null,
    province: detail?.province ?? '',
    city: detail?.city ?? '',
    contact_name: detail?.contact_name ?? '',
    contact_phone: detail?.contact_phone ?? '',
    remark: detail?.remark ?? '',
    status: detail?.status ?? 1,
  }
}
type Draft = ReturnType<typeof draftOf>
export function validPhone(text: string) {
  const phone = text.trim()
  return (
    !phone ||
    (phone.length <= 32 &&
      /\d/.test(phone) &&
      /^[0-9+()（） .#-]+(?:(?:转|分机|ext\.?|x) *[0-9]+)?$/i.test(phone))
  )
}
export function createBody(draft: Draft): InstitutionCreate | undefined {
  if (!draft.institution_type || !draft.institution_name.trim()) return
  return {
    institution_name: draft.institution_name.trim(),
    institution_type: draft.institution_type,
    hospital_grade: draft.hospital_grade ?? null,
    province: draft.province?.trim() || null,
    city: draft.city?.trim() || null,
    contact_name: draft.contact_name.trim() || null,
    contact_phone: draft.contact_phone.trim() || null,
    remark: draft.remark.trim() || null,
    status: draft.status,
  }
}
export function changes(body: InstitutionCreate, original: InstitutionDetail): InstitutionUpdate {
  const patch: InstitutionUpdate = {}
  function compare<K extends keyof InstitutionUpdate>(key: K) {
    if (body[key] !== original[key]) patch[key] = body[key]
  }
  compare('institution_name')
  compare('institution_type')
  compare('hospital_grade')
  compare('province')
  compare('city')
  compare('contact_name')
  compare('contact_phone')
  compare('remark')
  return patch
}
export const disabledMessage = '医疗机构已停用，请先启用再编辑'
export function writeError(error: unknown) {
  if (error instanceof RequestError) {
    if (error.code === 'CANCELED' || error.status === 401) return ''
    if (error.code === 'INSTITUTION_DISABLED') return disabledMessage
    if (error.code === 'INSTITUTION_CODE_EXHAUSTED') return '机构编码已用尽，无法新增'
    if (error.status === 404) return '医疗机构不存在，请刷新列表'
    if (error.status === 422) return '提交内容无效，请检查填写的资料'
    if (error.status && error.status >= 400 && error.status < 500) return error.message
  }
  return '操作结果暂时无法确认，请先在列表中查询并核对详情，避免重复提交'
}
