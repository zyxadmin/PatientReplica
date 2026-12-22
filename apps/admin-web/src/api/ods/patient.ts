import type { operations } from '@/types/generated/openapi'
import { isRecord, request, RequestError } from '@/utils/request'
import { mockMode, path, recordPath, type RecordQuery, type Schema } from './index'
import { fileDetail, odsId, recordGuard } from './validate'

type DetailHeaders = NonNullable<operations['list_ods_raw_records']['parameters']['header']>
type TraceFile = Schema['FileDetail'] & { patient_trace: Schema['PatientTrace'] }

function invalid(): never {
  throw new RequestError('请检查脱敏患者编号和查询条件', 'INVALID_QUERY')
}

function patientHeader(number: string) {
  if (mockMode) throw new RequestError('开发预览不提供患者追溯', 'ODS_NOT_READY')
  if (!number.trim()) invalid()
  // 只用 trim 判断空白，匹配使用原始输入。逐字节转换避免长输入展开为函数参数。
  let binary = ''
  for (const byte of new TextEncoder().encode(number)) binary += String.fromCharCode(byte)
  return btoa(binary).replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '')
}

function success(body: unknown): body is { data: unknown } {
  return isRecord(body) && body.code === 'SUCCESS' && typeof body.message === 'string'
}

function mapFailure(error: RequestError) {
  return error.status === 503
    ? new RequestError('患者追溯暂不可用，请稍后重试', error.code, 503, error.requestId)
    : error
}

function tracedFile(data: unknown, file: string, batch: string): data is TraceFile {
  if (!fileDetail(data) || data.id !== file || data.batch_id !== batch || !data.patient_trace)
    return false
  const { sheets, matched_total } = data.patient_trace
  const ids = new Set<string>()
  let total = 0
  for (const sheet of sheets) {
    if (ids.has(sheet.sheet_id)) return false
    ids.add(sheet.sheet_id)
    if (sheet.queryable) {
      if (sheet.matched_count === null || (sheet.matched_count > 0 && !sheet.first_cursor))
        return false
      total += sheet.matched_count
    } else if (sheet.matched_count !== null || !sheet.reason) return false
  }
  return total === matched_total
}

export async function getPatientTrace(
  file: string,
  batch: string,
  number: string,
  signal: AbortSignal,
) {
  const odsPatient = { 'X-ODS-Patient-No': patientHeader(number) } satisfies NonNullable<
    operations['get_ods_file']['parameters']['header']
  >
  const body = await request.json(
    {
      method: 'get',
      path: path('/api/v1/ods/files/{file_id}', file),
      signal,
      odsPatient,
      mapFailure,
    },
    200,
    (v): v is { data: TraceFile } => success(v) && tracedFile(v.data, file, batch),
  )
  const { patient_trace: trace, ...detail } = body.data
  return { trace, detail }
}

export async function listPatientRecords(
  file: string,
  sheet: string,
  number: string,
  query: RecordQuery,
  signal: AbortSignal,
) {
  if (!odsId(file) || !query.cursor || query.start_row != null) invalid()
  const { cursor, column_nos, limit = 20 } = query
  const odsPatient = {
    'X-ODS-Patient-No': patientHeader(number),
    'X-ODS-File-Id': file,
  } satisfies DetailHeaders
  const accepts = recordGuard(sheet, column_nos ?? [], limit)
  const body = await request.json(
    {
      method: 'get',
      path: recordPath(sheet, { cursor, column_nos, limit }),
      signal,
      odsPatient,
      mapFailure,
    },
    200,
    (v): v is { data: Schema['RecordPage'] } => {
      if (!success(v) || !accepts(v.data)) return false
      const page = v.data
      // 选列可能不含编号。编号列可见时整页核对，异常时不展示任何一行。
      const index = page.columns.findIndex(
        (c) => page.headers[1]?.[c.column_no - 1] === '脱敏患者编号',
      )
      return index < 0
        ? !!column_nos?.length
        : page.items.every((row) => row.raw_data[index] === number)
    },
  )
  return body.data
}
