<script setup lang="ts">
import { onMounted, computed, ref, provide } from 'vue'
import ImportActions from './ImportActions.vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/useAuthStore'
import { voidState } from './voiding'
import { ElButton } from 'element-plus'
import { getFile, listSheets, listDictionary, odsId, type Schema } from '@/api/ods'
import { dateTime, num, useRead, progress, taskTypes } from './read'
import { useTracker, fileTracker, active, taskHint } from './tracking'
import ReadState from './ReadState.vue'
import PagedList from './PagedList.vue'
import StatusTag from './StatusTag.vue'
import ImportTasks from './ImportTasks.vue'
import IssueList from './IssueList.vue'
import RawGrid from './RawGrid.vue'
import PatientTrace from './PatientTrace.vue'
const props = defineProps<{ id: string; batch: string }>()
const emit = defineEmits<{ changed: [] }>()
const auth = useAuthStore()
const revision = ref(0)
const needsRead = ref(false)
function invalidate() {
  if ((tab.value === 'raw' && sheet.value) || tab.value === 'dictionary') needsRead.value = true
  revision.value++
  emit('changed')
}
const route = useRoute()
const tabs = {
  info: '文件详情',
  raw: '原始数据',
  dictionary: '字段字典',
  issues: '导入异常',
  patient: '患者追溯',
}
type Tab = keyof typeof tabs
const router = useRouter()
const visibleTabs = computed(() =>
  auth.canReadRecords ? tabs : { info: tabs.info, issues: tabs.issues },
)
const tab = computed<Tab>(() => {
  const value = route.query.view
  if (!auth.canReadRecords && value !== 'issues') return 'info'
  return value === 'raw' || value === 'dictionary' || value === 'issues' || value === 'patient'
    ? value
    : 'info'
})
const sheet = computed(() => (odsId(route.query.sheet) ? route.query.sheet : ''))
function show(view: Tab, id?: string) {
  void router
    .replace({
      query: {
        batch: props.batch || undefined,
        file: props.id,
        tab: route.query.tab === 'issues' ? 'issues' : undefined,
        view,
        sheet: id,
      },
    })
    .then((failure) => {
      if (!failure) needsRead.value = false
    })
}
function position(v: unknown) {
  return typeof v === 'string' && /^[1-9]\d*$/.test(v) && Number.isSafeInteger(Number(v))
    ? Number(v)
    : undefined
}
const target = computed(() =>
  sheet.value === route.query.sheet
    ? { row: position(route.query.row), col: position(route.query.col) }
    : {},
)
const { data: f, error, loading, run } = useRead<Schema['FileDetail']>()
const voids = voidState(auth.user!)
function disposition(item?: Schema['FileDetail']) {
  if (item) f.value = item
  if (item?.voided_at) tracker.stop()
  refresh()
}
const tracker = useTracker(refresh)
provide(fileTracker, tracker)
const { data: live, error: taskError } = tracker
const tracking = computed(() => !!tracker.id.value && (!live.value || active(live.value.status)))
function showHistory(item: Schema['FileDetail']) {
  if (!item.voided_at || item.id !== f.value?.id || item.batch_id !== f.value.batch_id) return
  voids.done(item)
  tracker.stop()
  f.value = item
}
function observe(tasks: Schema['ImportTask'][]) {
  if (f.value?.voided_at) return
  const tracked = tasks.find((t) => t.id === tracker.id.value)
  if (tracked && !active(tracked.status)) tracker.settle(tracked)
  // 兼容旧详情无前序和读取详情后新增的任务。历史只用于跟踪，不能授权重新导入。
  const running = tasks.find((t) => active(t.status))
  if (
    running &&
    !tracking.value &&
    tracker.id.value !== running.id &&
    (f.value?.latest_task_id !== running.id || active(f.value.status))
  ) {
    tracker.follow(props.id, running.id)
  }
}
function accepted(task: Schema['ImportTask']) {
  tracker.follow(props.id, task.id, active(task.status) ? task : undefined)
  invalidate()
  void load()
}
function refresh() {
  invalidate()
  void load()
}
async function reload() {
  const before = f.value
  const item = await load()
  if (
    item &&
    (item.latest_task_id !== before?.latest_task_id || item.updated_at !== before?.updated_at)
  )
    invalidate()
  return item
}
async function load() {
  const file = await run(async (s) => {
    const item = await getFile(props.id, s)
    if (props.batch && item.batch_id !== props.batch) throw new Error()
    if (voids.confirmed(item.batch_id, item.id) && !item.voided_at) throw new Error()
    if (item.voided_at) voids.done(item)
    return item
  }, true)
  if (!file || f.value !== file) return
  if (file.voided_at) tracker.stop()
  else if (active(file.status) || file.action_block_reason === 'ACTIVE_TASK') {
    if (file.latest_task_id && tracker.id.value !== file.latest_task_id)
      tracker.follow(file.id, file.latest_task_id)
  } else if (tracking.value) {
    // 详情先确认结束时，并行读出的工作表、历史等可能仍是结束前的快照。
    tracker.stop()
    invalidate()
  } else if (tracker.id.value && tracker.id.value !== file.latest_task_id) {
    tracker.stop()
  }
  return file
}
onMounted(load)
function choose(item: Schema['SheetRow']) {
  if (item.sheet_type === 'DICTIONARY') {
    show('dictionary')
    return
  }
  show('raw', item.id)
}
</script>
<template>
  <ReadState :error="f ? '' : error" :loading="!f && loading" @retry="load">
    <template v-if="f">
      <header class="spread">
        <div>
          <div class="line">
            <h1>{{ f.file_name }}</h1>
            <StatusTag :status="tracking && live ? live.status : f.status" /><span
              v-if="f.voided_at"
              >已作废</span
            >
          </div>
          <p>
            批次 {{ f.batch_id }} · {{ num(f.file_size) }} 字节 · {{ f.uploaded_by }} 于
            {{ dateTime(f.created_at) }}（北京）上传
          </p>
        </div>
        <ElButton :loading="loading" @click="refresh">刷新</ElButton>
      </header>
      <section class="panel">
        <div class="spread" aria-label="文件当前累计结果" role="group">
          <h2>{{ f.voided_at ? '文件历史累计结果' : '文件累计结果' }}</h2>
          <div>
            已识别行数<strong>{{ num(f.total_rows) }}</strong>
          </div>
          <div>
            成功导入<strong>{{ num(f.success_rows) }}</strong>
          </div>
          <div>
            未解决失败行 <strong>{{ num(f.failed_rows) }}</strong>
          </div>
        </div>
        <p v-if="error" role="alert">当前显示上次结果，刷新失败。{{ error }}</p>
        <ReadState
          v-if="taskError && !tracker.inDialog.value"
          :loading="false"
          :error="taskError"
          @retry="tracker.load"
        />
        <div v-if="tracking && live && !taskError" class="note">
          <p>
            {{ taskTypes[live.task_type] }} · 本次{{ progress(live) }} · 成功
            {{ num(live.success_rows) }} 行 · 失败 {{ num(live.failed_rows) }} 行
          </p>
          <p>{{ taskHint(live) }}</p>
        </div>
        <ImportActions
          v-if="auth.canReprocess || auth.canVoid"
          :key="Number(auth.canReprocess)"
          :item="f"
          :disabled="loading || !!error || tracking"
          :reload="reload"
          @accepted="accepted"
          @disposition="disposition"
          @refresh="refresh"
        />
      </section>
      <section v-if="f.voided_at" class="panel">
        <h2>作废记录</h2>
        <p class="note">
          {{ f.voided_by || '未记录操作人' }} · {{ dateTime(f.voided_at) }}（北京） ·
          历史结果不再计入有效统计
        </p>
        <p v-if="auth.canReadRecords" class="void-reason">
          作废原因 · {{ f.void_reason || '未记录' }}
        </p>
      </section>
      <section class="panel flush">
        <div class="tabs">
          <button
            v-for="(label, key) in visibleTabs"
            :key="key"
            :aria-pressed="tab === key"
            @click="tab !== key && show(key)"
          >
            {{ label }}
          </button>
        </div>
        <template v-if="tab === 'info' || (tab === 'raw' && !sheet)">
          <div class="spread pad">
            <h2>工作表与数据域</h2>
            <small
              >字典行不计入业务记录 · {{ f.scan_complete ? '扫描完成' : '扫描尚未完成' }}</small
            >
          </div>
          <!-- @vue-generic {Schema['SheetRow']} -->
          <PagedList
            label="工作表列表"
            :refresh-key="revision"
            :load="(q, s) => listSheets(id, q, s)"
            empty="暂无工作表，请检查扫描进度"
            v-slot="{ items }"
          >
            <table>
              <thead>
                <tr>
                  <th>工作表</th>
                  <th>数据域</th>
                  <th class="num">成功行</th>
                  <th class="num">失败行</th>
                  <th>状态</th>
                  <th v-if="auth.canReadRecords" class="end">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="item in items" :key="item.id">
                  <td class="wrap">{{ item.sheet_no }} · {{ item.sheet_name }}</td>
                  <td class="wrap">
                    {{
                      item.sheet_type === 'DICTIONARY'
                        ? '字段字典'
                        : (item.data_domain ?? (auth.canReadRecords ? '待识别' : '—'))
                    }}
                  </td>
                  <td class="num">
                    {{ item.sheet_type === 'BUSINESS' ? num(item.success_rows) : '—' }}
                  </td>
                  <td class="num">
                    {{ item.sheet_type === 'BUSINESS' ? num(item.failed_rows) : '—' }}
                  </td>
                  <td><StatusTag :status="item.status" /></td>
                  <td v-if="auth.canReadRecords" class="end">
                    <ElButton
                      link
                      type="primary"
                      :disabled="item.sheet_type === 'UNKNOWN'"
                      @click="choose(item)"
                      >{{ item.sheet_type === 'DICTIONARY' ? '查看字典' : '浏览' }}</ElButton
                    >
                  </td>
                </tr>
              </tbody>
            </table></PagedList
          >
        </template>
        <ElButton
          v-else-if="needsRead && (tab === 'raw' || tab === 'dictionary')"
          @click="needsRead = false"
          >{{ tab === 'raw' ? '重新读取原始记录' : '重新读取字段字典' }}</ElButton
        >
        <RawGrid
          v-else-if="tab === 'raw'"
          :refresh-key="revision"
          :key="[sheet, target.row, target.col].join('/')"
          :file="id"
          :id="sheet"
          :row="target.row"
          :col="target.col"
          @change="show('raw')"
          @issues="show('issues')"
        />
        <!-- @vue-generic {Schema['DictionaryEntry']} -->
        <PagedList
          v-else-if="tab === 'dictionary'"
          label="字段字典"
          :refresh-key="revision"
          :load="(q, s) => listDictionary(id, q, s)"
          empty="尚无字段字典"
          v-slot="{ items }"
        >
          <table>
            <thead>
              <tr>
                <th>字典行号</th>
                <th>原序号</th>
                <th>工作表 / 数据域</th>
                <th>原列号</th>
                <th>类别</th>
                <th>字段名称</th>
                <th>类型</th>
                <th>单位</th>
                <th>优先级</th>
                <th>备注</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="d in items" :key="d.row_no">
                <td>{{ d.row_no }}</td>
                <td>{{ d.sequence ?? '—' }}</td>
                <td class="wrap">
                  {{ d.sheet_name ?? '—' }}<small>{{ d.data_domain ?? '—' }}</small>
                </td>
                <td>{{ d.column_no ?? '—' }}</td>
                <td class="wrap">{{ d.category ?? '—' }}</td>
                <td class="wrap">{{ d.field_name ?? '—' }}</td>
                <td>{{ d.data_type ?? '—' }}</td>
                <td>{{ d.unit ?? '—' }}</td>
                <td>{{ d.priority ?? '—' }}</td>
                <td class="wrap">{{ d.remark ?? '—' }}</td>
              </tr>
            </tbody>
          </table></PagedList
        >
        <IssueList v-else-if="tab === 'issues'" :file="id" :refresh-key="revision" />
        <PatientTrace v-else :key="revision" :file="id" :batch="f.batch_id" @voided="showHistory" />
      </section>
      <ImportTasks
        v-if="tab === 'info' || revision > 0"
        :refresh-key="revision"
        :id="id"
        :live="live"
        @observed="observe"
        @finished="refresh"
      />
    </template>
  </ReadState>
</template>
