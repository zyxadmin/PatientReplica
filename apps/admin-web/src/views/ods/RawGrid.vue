<script setup lang="ts">
import { computed, nextTick, onMounted, ref, useTemplateRef, watch } from 'vue'
import { ElButton } from 'element-plus'
import AppDialog from '@/components/common/AppDialog.vue'
import { getSheet, listRecords, type Schema, type RecordQuery } from '@/api/ods'
import { listPatientRecords } from '@/api/ods/patient'
import { columnWindow, groupsFor, windowSize } from './columns'
import ReadState from './ReadState.vue'
import { useRead } from './read'
const props = defineProps<{
  id: string
  file: string
  row?: number
  col?: number
  refreshKey: number
  patient?: { number: string; firstCursor: string; count: number }
}>()
const emit = defineEmits<{ change: []; issues: []; expired: []; loaded: [] }>()
const {
  data: sheet,
  error: sheetError,
  loading: sheetLoading,
  run: readSheet,
} = useRead<Schema['SheetDetail']>()
const { data, error, loading, run, conflict, cursorExpired, clear } =
  useRead<Schema['RecordPage']>()
const restarted = ref(false)
const width = computed(() => sheet.value?.headers?.[1]?.length ?? 0)
const groups = computed(() => (data.value ? groupsFor(data.value) : []))
const selected = ref<number[]>([]),
  draft = ref<number[]>([]),
  pick = ref(false),
  term = ref(''),
  segment = ref(0)
const filtered = computed(() =>
  Array.from({ length: width.value }, (_, i) => i + 1).filter(
    (n) =>
      !term.value ||
      String(n).includes(term.value) ||
      sheet.value?.headers?.[1]?.[n - 1]?.includes(term.value),
  ),
)
const line = ref<number | undefined>(props.row)
const pages = ref<RecordQuery[]>([])
const current = ref<RecordQuery>({})
const target = ref(props.row)
const scroll = useTemplateRef('scroll')
const text = ref(''),
  address = ref(''),
  open = ref(false)
function inspect(value: string, row: number, col: number) {
  address.value = '第 ' + row + ' 行 · 第 ' + col + ' 列'
  text.value = value
  open.value = true
}
async function init() {
  clear()
  open.value = pick.value = false
  text.value = ''
  const result = await readSheet(async (signal) => {
    const result = await getSheet(props.id, signal)
    if (result.file_id !== props.file) throw new Error()
    // 详情尚无表头时，只请求一行取得完整列坐标，之后按目标列所在窗口查询。
    if (!props.patient && result.sheet_type === 'BUSINESS' && !result.headers?.[1]?.length) {
      const { headers } = await listRecords(props.id, { limit: 1, start_row: props.row }, signal)
      return { ...result, headers }
    }
    return result
  })
  if (result?.sheet_type === 'BUSINESS' && result === sheet.value) {
    if (!selected.value.length || selected.value.some((n) => n > width.value))
      selected.value = columnWindow(width.value, props.col)
    start(target.value)
  }
}
onMounted(init)
watch(() => props.refreshKey, init)
async function load() {
  const query = current.value
  const patient = props.patient
  const result = await run((s) =>
    patient
      ? listPatientRecords(props.file, props.id, patient.number, query, s)
      : listRecords(props.id, query, s),
  )
  if (query !== current.value) return
  if (query.cursor && cursorExpired.value) {
    if (patient) {
      emit('expired')
      return
    }
    start()
    restarted.value = true
    return
  }
  if (!result) return
  if (patient && sheet.value && !width.value) {
    // 表头仅从已限定患者的第一页补齐，不另发普通记录探测。
    sheet.value = { ...sheet.value, headers: result.headers }
    if (width.value > windowSize && !selected.value.length) {
      block(1)
      return
    }
  }
  if (patient) emit('loaded')
  await nextTick()
  const hit = scroll.value?.querySelector('.hit')
  if (hit && scroll.value)
    scroll.value.scrollLeft = Math.max(
      0,
      hit.getBoundingClientRect().left - scroll.value.getBoundingClientRect().left - 100,
    )
}
function start(row?: number) {
  restarted.value = false
  target.value = row
  line.value = row
  pages.value = []
  current.value = {
    ...(props.patient ? { cursor: props.patient.firstCursor } : { start_row: row }),
    limit: 20,
    column_nos: selected.value,
  }
  void load()
}
function next() {
  restarted.value = false
  if (!data.value?.next_cursor) return
  pages.value.push(current.value)
  current.value = { limit: 20, cursor: data.value.next_cursor, column_nos: selected.value }
  void load()
}
function previous() {
  const previous = pages.value.pop()
  if (!previous) return
  current.value = previous
  void load()
}
function choose() {
  draft.value = selected.value.length
    ? [...selected.value]
    : Array.from({ length: width.value }, (_, i) => i + 1)
  term.value = ''
  segment.value = 0
  pick.value = true
}
function apply() {
  selected.value = draft.value.length === width.value ? [] : [...draft.value].sort((a, b) => a - b)
  pick.value = false
  start(target.value)
}
function block(n: number) {
  selected.value = columnWindow(width.value, n)
  start(target.value)
}
const missing = computed(
  () =>
    target.value &&
    !pages.value.length &&
    data.value &&
    data.value.items[0]?.row_no !== target.value,
)
</script>
<template>
  <div class="spread pad">
    <div>
      <ElButton link type="primary" @click="$emit('change')">{{
        patient ? '返回患者查询结果' : '切换工作表'
      }}</ElButton>
      {{ sheet?.sheet_name }} {{ sheet?.data_domain }}
      <small v-if="patient" class="patient-label"
        >患者编号 {{ patient.number }} · 共 {{ patient.count }} 条原始记录</small
      >
    </div>
    <form v-if="sheet?.sheet_type === 'BUSINESS'" class="line" @submit.prevent="start(line)">
      <ElButton v-if="width" @click="choose"
        >选列 {{ selected.length || width }} / {{ width }}</ElButton
      >
      <input
        v-if="!patient"
        class="jump"
        aria-label="Excel 原行号"
        type="number"
        min="1"
        max="1048576"
        required
        v-model.number="line"
        placeholder="原行号"
      />
      <ElButton v-if="!patient" native-type="submit">定位行</ElButton>
    </form>
  </div>
  <ReadState :loading="sheetLoading" :error="sheetError" @retry="init">
    <div v-if="sheet?.sheet_type !== 'BUSINESS'" class="feedback">
      该工作表没有业务记录，请核对字段字典或导入异常。
    </div>
    <template v-else>
      <div v-if="width > windowSize" class="line pad">
        <ElButton :disabled="(selected[0] ?? 1) <= 1" @click="block((selected[0] ?? 1) - 1)"
          >上一组列</ElButton
        >
        <span>原列 {{ selected[0] }} – {{ selected.at(-1) }} / {{ width }}</span>
        <ElButton
          :disabled="(selected.at(-1) ?? width) >= width"
          @click="block((selected.at(-1) ?? width) + 1)"
          >下一组列</ElButton
        >
      </div>
      <ReadState
        :loading="loading"
        :error="error"
        :retry-label="conflict ? '重新查询' : '重试'"
        @retry="conflict ? start() : load()"
      >
        <template v-if="data">
          <div v-if="restarted" role="status" class="notice">
            记录已更新，已重新加载第一页并保留选列。
          </div>
          <div v-if="target && !pages.length" role="status" class="notice">
            <template v-if="missing"
              >第 {{ target }} 行未返回原始记录。{{
                data.items.length ? '下方从第 ' + data.items[0]?.row_no + ' 行开始。' : ''
              }}</template
            >
            <template v-else
              >已定位第 {{ target }} 行{{
                target === props.row && props.col
                  ? ' · 第 ' +
                    props.col +
                    ' 列' +
                    (data.columns.some((c) => c.column_no === props.col) ? '' : '（当前未显示）')
                  : ''
              }}</template
            >
            <ElButton v-if="props.row" link type="primary" @click="$emit('issues')"
              >查看异常</ElButton
            >
          </div>
          <div ref="scroll" class="scroll raw" tabindex="0" aria-label="原始记录">
            <table>
              <thead>
                <tr>
                  <th rowspan="2">原行号</th>
                  <th v-for="g in groups" :key="g.key" :colspan="g.span" scope="colgroup">
                    {{ g.title }}
                  </th>
                </tr>
                <tr>
                  <th v-for="c in data.columns" :key="c.column_no" scope="col">
                    {{ data.headers[1]?.[c.column_no - 1] ?? c.field_name ?? '未命名' }}
                    <small>列 {{ c.column_no }}</small>
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="r in data.items" :key="r.id" :class="{ located: r.row_no === target }">
                  <th scope="row">{{ r.row_no }}</th>
                  <td
                    v-for="(c, i) in data.columns"
                    :key="c.column_no"
                    :class="{
                      hit: r.row_no === target && target === props.row && c.column_no === props.col,
                    }"
                  >
                    <span v-if="r.raw_data[i] === null" class="empty">空值</span
                    ><span v-else-if="r.raw_data[i] === ''" class="empty">空字符串</span>
                    <button
                      v-else
                      class="cell"
                      :aria-label="'查看第 ' + r.row_no + ' 行第 ' + c.column_no + ' 列原文'"
                      @click="inspect(r.raw_data[i]!, r.row_no, c.column_no)"
                    >
                      {{ r.raw_data[i] }}
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <div v-if="!data.items.length" class="feedback">当前范围暂无原始记录</div>
          <footer class="pager">
            <span>每页最多 20 行</span>
            <ElButton :disabled="!pages.length && !target" link type="primary" @click="start()"
              >回到开头</ElButton
            >
            <ElButton :disabled="!pages.length" @click="previous">上一页</ElButton>
            <ElButton :disabled="!data.next_cursor" @click="next">下一页</ElButton>
          </footer>
        </template>
      </ReadState>
    </template>
  </ReadState>
  <AppDialog v-model="pick" title="按原列号选择字段" :width="620">
    <div class="ods-picker">
      <input
        type="search"
        aria-label="搜索列号或字段名"
        v-model.trim="term"
        @input="segment = 0"
        placeholder="列号或字段名"
      />
      <div class="chooser">
        <label v-for="n in filtered.slice(segment, segment + 32)" :key="n"
          ><input
            type="checkbox"
            v-model="draft"
            :value="n"
            :disabled="draft.length >= windowSize && !draft.includes(n)"
          />列 {{ n }} {{ sheet?.headers?.[1]?.[n - 1] ?? '未命名' }}</label
        >
      </div>
      <div>
        已选 {{ draft.length }} / {{ windowSize }}
        <ElButton link type="primary" @click="draft = []">清空</ElButton>
        <ElButton link type="primary" @click="draft = filtered.slice(segment, segment + 32)"
          >选中本组</ElButton
        >
        <ElButton :disabled="!segment" @click="segment -= 32">上一组</ElButton
        ><ElButton :disabled="segment + 32 >= filtered.length" @click="segment += 32"
          >下一组</ElButton
        >
      </div>
    </div>
    <template #footer
      ><ElButton @click="pick = false">取消</ElButton
      ><ElButton :disabled="!draft.length" type="primary" @click="apply"
        >应用选列</ElButton
      ></template
    >
  </AppDialog>
  <AppDialog v-model="open" :title="address" :width="650" @closed="text = ''"
    ><div class="ods-text">{{ text }}</div>
    <template #footer><ElButton @click="open = false">关闭</ElButton></template></AppDialog
  >
</template>
<style scoped lang="scss">
.patient-label {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
