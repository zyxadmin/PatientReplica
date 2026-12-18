import type { components, operations, paths } from '@/types/generated/openapi'
import { timestamp, url } from '@/utils/query'
import { isRecord, request, RequestError } from '@/utils/request'

const root = '/api/v1/medical-institutions' satisfies keyof paths
const summary = '/api/v1/medical-institutions/summary' satisfies keyof paths
const preview = '/api/v1/medical-institutions/next-code' satisfies keyof paths
type Schema = components['schemas']
type List = operations['list_medical_institutions']
type Preview = operations['preview_medical_institution_code']
type Detail = operations['get_medical_institution']
export type InstitutionQuery = NonNullable<List['parameters']['query']>
export type InstitutionRow = Schema['InstitutionRow']
export type InstitutionPage = Schema['InstitutionPage']
export type InstitutionSummary = Schema['InstitutionSummary']
export type InstitutionDetail = Schema['InstitutionDetail']
export type InstitutionCreate = Schema['InstitutionCreate']
export type InstitutionUpdate = Schema['InstitutionUpdate']
export type InstitutionStatus = Schema['InstitutionStatus']['status']

export function validCode(code: unknown) {
  return typeof code === 'string' && /^MI[0-9]{6}$/.test(code)
}

function dataOf(value: unknown) {
  if (
    isRecord(value) &&
    value.code === 'SUCCESS' &&
    typeof value.message === 'string' &&
    isRecord(value.data)
  )
    return value.data
}
function nullableText(value: unknown) {
  return value === null || typeof value === 'string'
}
function row(item: unknown) {
  return (
    isRecord(item) &&
    typeof item.id === 'string' &&
    /^[1-9]\d{0,19}$/.test(item.id) &&
    validCode(item.institution_code) &&
    typeof item.institution_name === 'string' &&
    typeof item.institution_type === 'number' &&
    Number.isInteger(item.institution_type) &&
    (item.hospital_grade === null || Number.isInteger(item.hospital_grade)) &&
    nullableText(item.province) &&
    nullableText(item.city) &&
    nullableText(item.contact_name) &&
    nullableText(item.contact_phone) &&
    (item.status === 0 || item.status === 1) &&
    timestamp(item.created_at) &&
    timestamp(item.updated_at)
  )
}
function detail(id?: string, status?: InstitutionStatus) {
  return (value: unknown): value is Detail['responses'][200]['content']['application/json'] => {
    const data = dataOf(value)
    return (
      !!data &&
      row(data) &&
      nullableText(data.remark) &&
      (id === undefined || data.id === id) &&
      (status === undefined || data.status === status)
    )
  }
}

export async function listInstitutions(query: InstitutionQuery, signal: AbortSignal) {
  type Response = List['responses'][200]['content']['application/json']
  const body = await request.get(
    url(root, query),
    (value): value is Response => {
      const data = dataOf(value)
      return (
        !!data &&
        data.page === (query.page ?? 1) &&
        data.page_size === (query.page_size ?? 20) &&
        isCount(data.total) &&
        Array.isArray(data.items) &&
        data.items.length <= Math.min(data.total, data.page_size) &&
        data.items.every(row)
      )
    },
    signal,
  )
  return body.data
}
function isCount(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
}
export async function getInstitutionSummary(signal: AbortSignal) {
  type Response =
    operations['get_medical_institution_summary']['responses'][200]['content']['application/json']
  const body = await request.get(
    summary,
    (value): value is Response => {
      const data = dataOf(value)
      return (
        !!data &&
        isCount(data.total) &&
        isCount(data.enabled_count) &&
        isCount(data.disabled_count) &&
        data.total === data.enabled_count + data.disabled_count
      )
    },
    signal,
  )
  return body.data
}
export async function nextCode(signal: AbortSignal) {
  type Response = Preview['responses'][200]['content']['application/json']
  try {
    const body = await request.get(
      preview,
      (value): value is Response => validCode(dataOf(value)?.institution_code),
      signal,
    )
    return body.data.institution_code
  } catch (error) {
    if (error instanceof RequestError && error.code === 'INSTITUTION_CODE_EXHAUSTED')
      throw new RequestError('机构编码已用尽，无法新增', error.code, error.status, error.requestId)
    throw error
  }
}
function byId(id: Detail['parameters']['path']['id']) {
  return root + '/' + encodeURIComponent(id)
}
export async function getInstitution(id: string, signal: AbortSignal) {
  return (await request.get(byId(id), detail(id), signal)).data
}
export async function createInstitution(
  body: InstitutionCreate,
  csrf: string,
  signal: AbortSignal,
) {
  return (
    await request.json(
      { method: 'post', path: root, body, csrf, signal },
      201,
      detail(undefined, body.status),
    )
  ).data
}
export async function updateInstitution(
  id: string,
  body: InstitutionUpdate,
  csrf: string,
  signal: AbortSignal,
) {
  return (
    await request.json({ method: 'patch', path: byId(id), body, csrf, signal }, 200, detail(id))
  ).data
}
export async function setInstitutionStatus(
  id: string,
  status: InstitutionStatus,
  csrf: string,
  signal: AbortSignal,
) {
  const body: Schema['InstitutionStatus'] = { status }
  return (
    await request.json(
      { method: 'patch', path: byId(id) + '/status', body, csrf, signal },
      200,
      detail(id, status),
    )
  ).data
}
