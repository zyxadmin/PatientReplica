<script setup lang="ts">
import { onMounted, computed, ref } from 'vue'
import ImportActions from './ImportActions.vue'
import { useRoute, useRouter } from 'vue-router'
import { ElButton } from 'element-plus'
import { getFile, listSheets, listDictionary, odsId, type Schema } from '@/api/ods'
import { dateTime, num, useRead } from './read'
import ReadState from './ReadState.vue'
import PagedList from './PagedList.vue'
import StatusTag from './StatusTag.vue'
import ImportTasks from './ImportTasks.vue'
import IssueList from './IssueList.vue'
import RawGrid from './RawGrid.vue'
const props = defineProps<{ id: string; batch: string }>()
const emit = defineEmits<{ changed: [] }>()
const revision = ref(0)
function refresh() {
  load()
  emit('changed')
}
const route = useRoute()
const tabs = { info: '文件详情', raw: '原始数据', dictionary: '字段字典', issues: '导入异常' }
type Tab = keyof typeof tabs
const router = useRouter()
const tab = computed<Tab>(() => {
  const value = route.query.view
  return value === 'raw' || value === 'dictionary' || value === 'issues' ? value : 'info'
})
const sheet = computed(() => (odsId(route.query.sheet) ? route.query.sheet : ''))
function show(view: Tab, id?: string) {
  void router.replace({
    query: {
      batch: props.batch || undefined,
      file: props.id,
      tab: route.query.tab === 'issues' ? 'issues' : undefined,
      view,
      sheet: id,
    },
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
function load() {
  void run(async (s) => {
    const item = await getFile(props.id, s)
    if (props.batch && item.batch_id !== props.batch) throw new Error()
    return item
  })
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
  <ReadState :error="error" :loading="loading" @retry="load">
    <template v-if="f">
      <header class="spread">
        <div>
          <div class="line">
            <h1>{{ f.file_name }}</h1>
            <StatusTag :status="f.status" /><span v-if="f.voided_at">已作废</span>
          </div>
          <p>
            批次 {{ f.batch_id }} · {{ num(f.file_size) }} 字节 · {{ f.uploaded_by }} 于
            {{ dateTime(f.created_at) }}（北京）上传
          </p>
        </div>
        <div class="line">
          <ImportActions :item="f" @history="revision++" @refresh="refresh" /><ElButton
            @click="load"
            >刷新</ElButton
          >
        </div>
      </header>
      <p v-if="f.voided_at" class="note">
        作废原因 {{ f.void_reason }} {{ f.voided_by }} · {{ dateTime(f.voided_at) }}（北京）
      </p>
      <section class="panel flush">
        <div class="tabs">
          <button
            v-for="(label, key) in tabs"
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
                  <th class="end">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="item in items" :key="item.id">
                  <td class="wrap">{{ item.sheet_no }} · {{ item.sheet_name }}</td>
                  <td class="wrap">
                    {{
                      item.sheet_type === 'DICTIONARY' ? '字段字典' : (item.data_domain ?? '待识别')
                    }}
                  </td>
                  <td class="num">
                    {{ item.sheet_type === 'BUSINESS' ? num(item.success_rows) : '—' }}
                  </td>
                  <td class="num">
                    {{ item.sheet_type === 'BUSINESS' ? num(item.failed_rows) : '—' }}
                  </td>
                  <td><StatusTag :status="item.status" /></td>
                  <td class="end">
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
        <RawGrid
          v-else-if="tab === 'raw'"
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
        <IssueList v-else :file="id" />
      </section>
      <ImportTasks v-if="tab === 'info' || revision > 0" :key="revision" :id="id" />
    </template>
  </ReadState>
</template>
