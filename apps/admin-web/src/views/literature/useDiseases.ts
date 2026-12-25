import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { RequestNotStarted, useAuthStore } from '@/stores/useAuthStore'
import { listDiseases, saveDisease, type Disease, type Mutation } from '@/api/literature'
import { RequestError } from '@/utils/request'
import { draftOf, matches, mutation, problem } from './disease'
type Review = { change: Mutation; kind: 'saved' | 'lost' | 'conflict' | 'gone'; saved?: Disease }

export function useDiseases(refresh: () => void) {
  const auth = useAuthStore()
  const lifetime = new AbortController()
  onBeforeUnmount(() => lifetime.abort())
  const rows = shallowRef<Disease[]>([])
  const page = ref(1),
    total = ref(0),
    busy = ref(false),
    readFailed = ref(false)
  const editing = ref(false),
    original = shallowRef<Disease>(),
    draft = ref(draftOf())
  const confirming = shallowRef<Disease>(),
    latest = shallowRef<Disease>()
  const notice = ref(''),
    locked = ref(false),
    pending = shallowRef<Review>()
  const issue = computed(() => problem(draft.value))
  const dirty = computed(
    () => editing.value && JSON.stringify(draft.value) !== JSON.stringify(draftOf(original.value)),
  )
  const changes = computed(() => mutation(draft.value, original.value))
  const canSave = computed(
    () =>
      auth.canManageDiseases &&
      editing.value &&
      !locked.value &&
      !busy.value &&
      !issue.value &&
      !!changes.value,
  )
  function clear() {
    editing.value = false
    original.value = undefined
    draft.value = draftOf()
    confirming.value = undefined
    locked.value = false
    latest.value = undefined
    notice.value = ''
  }
  function edit(row?: Disease) {
    clear()
    original.value = row
    draft.value = draftOf(row)
    editing.value = true
  }
  function read(index: number) {
    if (!auth.canManageDiseases || lifetime.signal.aborted)
      throw new RequestError('查询已取消', 'CANCELED')
    return auth.authorized((_, session) =>
      listDiseases(index, AbortSignal.any([session, lifetime.signal])),
    )
  }
  function show(data: Awaited<ReturnType<typeof read>>) {
    page.value = data.page
    total.value = data.total
    rows.value = data.items
  }
  async function load(index = 1) {
    if (busy.value || pending.value) return
    busy.value = true
    notice.value = ''
    readFailed.value = false
    try {
      show(await read(index))
    } catch {
      readFailed.value = true
      notice.value = '病种列表加载失败，请重试'
    } finally {
      busy.value = false
    }
  }
  onMounted(() => load())
  // 新增按唯一规范名查回。名称变化会改变排序，编辑和启停按稳定 ID 查找。
  async function reconcile(review: Review) {
    pending.value = review
    locked.value = true
    confirming.value = undefined
    notice.value = ''
    const { change, kind, saved } = review
    const id = saved?.id ?? change.original?.id
    try {
      let data = await read(id ? page.value : 1)
      const first = data
      let match: Disease | undefined
      let index = 1
      while (true) {
        match = data.items.find((r) => (id ? r.id === id : r.name_zh === change.body.name_zh))
        if (match) break
        if (index === first.page) index++
        if ((index - 1) * data.page_size >= data.total) break
        data = await read(index++)
      }
      if (lifetime.signal.aborted) return
      show(match ? data : first)
      pending.value = undefined
      refresh()
      if (kind === 'gone') {
        clear()
        notice.value = '该病种已不存在，已更新列表'
      } else if (
        kind === 'conflict' ||
        !match ||
        !matches(match, change) ||
        (saved && match.version !== saved.version)
      ) {
        latest.value = match
        notice.value =
          kind === 'conflict'
            ? '病种已更新，请对照新值。原草稿已锁定。'
            : '核对时未找到一致记录，请对照最新列表，勿重复提交。'
        if (!editing.value) locked.value = false
      } else {
        clear()
        notice.value = kind === 'lost' ? '已重新核对，当前记录与提交内容一致。' : '已保存病种'
      }
    } catch {
      notice.value =
        kind === 'saved'
          ? '保存成功，但核对失败，请重新核对。'
          : '无法核对最新状态，请重新核对，勿重复提交。'
    }
  }
  async function retry() {
    if (!pending.value || busy.value) return
    busy.value = true
    try {
      await reconcile(pending.value)
    } finally {
      busy.value = false
    }
  }
  async function write(change: Mutation) {
    if (!auth.canManageDiseases || busy.value || locked.value || lifetime.signal.aborted) return
    busy.value = true
    notice.value = ''
    try {
      const saved = await auth.authorized((csrf, session) =>
        saveDisease(change, csrf, AbortSignal.any([session, lifetime.signal])),
      )
      if (!lifetime.signal.aborted) await reconcile({ change, kind: 'saved', saved })
    } catch (e) {
      if (lifetime.signal.aborted || !auth.canManageDiseases) return
      confirming.value = undefined
      const err = e instanceof RequestError ? e : undefined
      if (err instanceof RequestNotStarted) notice.value = err.message
      else if (err?.code === 'DISEASE_NAME_CONFLICT') notice.value = '病种名称已存在，请修改中文名'
      else if (err?.code === 'VERSION_CONFLICT') await reconcile({ change, kind: 'conflict' })
      else if (err?.status === 404) await reconcile({ change, kind: 'gone' })
      else if (
        !err?.status ||
        err.status >= 500 ||
        err.status === 408 ||
        err.code === 'INVALID_RESPONSE'
      )
        await reconcile({ change, kind: 'lost' })
      else notice.value = err.status === 422 ? '请检查名称、别名和检索词是否符合要求' : err.message
    } finally {
      busy.value = false
    }
  }
  function save() {
    if (canSave.value && changes.value) void write(changes.value)
  }
  function toggle() {
    const row = confirming.value
    if (row) void write({ original: row, body: { version: row.version, enabled: !row.enabled } })
  }
  return {
    page,
    total,
    rows,
    busy,
    notice,
    readFailed,
    pending,
    editing,
    draft,
    original,
    confirming,
    latest,
    issue,
    dirty,
    locked,
    canSave,
    edit,
    clear,
    load,
    retry,
    save,
    toggle,
  }
}
