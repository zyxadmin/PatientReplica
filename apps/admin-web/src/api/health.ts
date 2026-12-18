import type { paths } from '@/types/generated/openapi'
import { isRecord, request } from '@/utils/request'

export const LIVE_PATH = '/api/v1/health/live'
export const READY_PATH = '/api/v1/health/ready'
type LiveResponse = paths[typeof LIVE_PATH]['get']['responses'][200]['content']['application/json']
type ReadyResponse =
  paths[typeof READY_PATH]['get']['responses'][200]['content']['application/json']

function isHealthBody(
  body: unknown,
): body is Omit<LiveResponse, 'data'> & { data: Record<string, unknown> } {
  return (
    isRecord(body) &&
    body.code === 'SUCCESS' &&
    typeof body.message === 'string' &&
    typeof body.request_id === 'string' &&
    isRecord(body.data)
  )
}

export function getLiveness(signal?: AbortSignal): Promise<LiveResponse> {
  return request.get<LiveResponse>(
    LIVE_PATH,
    (body): body is LiveResponse => isHealthBody(body) && body.data.status === 'ok',
    signal,
  )
}

export function getReadiness(signal?: AbortSignal): Promise<ReadyResponse> {
  return request.get<ReadyResponse>(
    READY_PATH,
    (body): body is ReadyResponse =>
      isHealthBody(body) && body.data.status === 'ready' && body.data.database === 'ok',
    signal,
  )
}
