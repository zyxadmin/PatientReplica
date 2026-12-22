import type { Schema } from '@/api/ods'
import { ref, shallowRef, onBeforeUnmount } from 'vue'
import { useAuthStore } from '@/stores/useAuthStore'
import { RequestError } from '@/utils/request'
export function useRead<T>() {
  const auth = useAuthStore(),
    data = shallowRef<T>(),
    error = ref(''),
    loading = ref(false),
    conflict = ref(false),
    cursorExpired = ref(false)
  let controller: AbortController | undefined
  function clear(retain = false) {
    controller?.abort()
    controller = undefined
    if (!retain) data.value = undefined
    error.value = ''
    loading.value = conflict.value = cursorExpired.value = false
  }
  onBeforeUnmount(clear)
  async function run(fetch: (signal: AbortSignal) => Promise<T>, retain = false) {
    clear(retain)
    const current = (controller = new AbortController())
    loading.value = true
    try {
      const result = await auth.authorized((_, session) =>
        fetch(AbortSignal.any([session, current.signal])),
      )
      if (current === controller) {
        data.value = result
        return result
      }
    } catch (e) {
      if (current !== controller || !auth.user) return
      const err = e instanceof RequestError ? e : null
      conflict.value = err?.status === 409
      cursorExpired.value = conflict.value && err?.code === 'ODS_CURSOR_EXPIRED'
      const text =
        err?.status === 503 && err.code === 'ODS_NOT_READY'
          ? '原始数据服务尚未就绪'
          : err?.status === 404
            ? '记录不存在或已不可用'
            : err?.status === 422
              ? '查询条件无效，请检查输入'
              : conflict.value
                ? '数据版本已变化，请重新查询'
                : (err?.message ?? '暂时无法加载，请重试')
      error.value = text + (err?.requestId ? ' · 请求号 ' + err.requestId : '')
    } finally {
      if (current === controller) loading.value = false
    }
  }
  return { run, clear, data, loading, error, conflict, cursorExpired }
}
export const states = ['等待中', '处理中', '成功', '部分成功', '失败', '无数据', '全部作废']
export const taskTypes = ['首次导入', '失败行重试', '整文件重扫']
export const num = (v: number) => v.toLocaleString('zh-CN')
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
export function dateTime(value: string) {
  return beijing.format(new Date(value)).replaceAll('/', '-')
}

export function progress(t: Schema['ImportTask']) {
  return (
    '已处理 ' +
    num(t.processed_rows) +
    ' 行' +
    (t.total_rows == null
      ? ' · 总量未知'
      : ' / ' +
        num(t.total_rows) +
        ' 行' +
        (t.progress_percent == null ? '' : ' · ' + t.progress_percent + '%'))
  )
}
