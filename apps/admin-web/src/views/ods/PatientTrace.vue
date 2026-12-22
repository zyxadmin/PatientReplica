<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { ElButton } from 'element-plus'
import type { Schema } from '@/api/ods'
import { getPatientTrace } from '@/api/ods/patient'
import { useAuthStore } from '@/stores/useAuthStore'
import RawGrid from './RawGrid.vue'
import ReadState from './ReadState.vue'
import { num, useRead } from './read'

const props = defineProps<{ file: string; batch: string }>()
const emit = defineEmits<{ voided: [file: Schema['FileDetail']] }>()
const auth = useAuthStore()
const draft = ref('')
const submitted = ref('')
const { data, loading, error, run, clear } = useRead<Awaited<ReturnType<typeof getPatientTrace>>>()
const trace = computed(() => data.value?.trace)
const selected = shallowRef<Schema['PatientSheet']>()
const refreshed = ref(false)
const notice = ref('')
const busy = computed(() => loading.value && submitted.value === draft.value)
// 单表完整域直接读行内数量。同域多表或不完整的域在首次出现处标出后端小计。
const domainNotes = computed(() => {
  const notes = new Map<string, string>()
  if (!trace.value) return notes
  const first = new Map<string, string>()
  const repeated = new Set<string>()
  for (const { data_domain, sheet_id } of trace.value.sheets) {
    if (!data_domain) continue
    if (first.has(data_domain)) repeated.add(data_domain)
    else first.set(data_domain, sheet_id)
  }
  for (const domain of trace.value.domains) {
    const id = first.get(domain.data_domain)
    if (id && (!domain.complete || repeated.has(domain.data_domain))) {
      notes.set(
        id,
        num(domain.matched_count) + (domain.complete ? ' 条（域合计）' : ' 条（域统计不完整）'),
      )
    }
  }
  return notes
})

function reset() {
  clear()
  draft.value = submitted.value = notice.value = ''
  selected.value = undefined
  refreshed.value = false
}
watch(() => auth.user, reset, { flush: 'sync' })

function canBrowse(sheet: Schema['PatientSheet']) {
  return sheet.queryable && (sheet.matched_count ?? 0) > 0 && !!sheet.first_cursor
}
function browse(sheet: Schema['PatientSheet']) {
  if (!canBrowse(sheet)) return
  notice.value = ''
  refreshed.value = false
  selected.value = sheet
}
async function search(number: string, reopen?: string) {
  if (!number.trim() || (loading.value && number === submitted.value)) return
  selected.value = undefined
  submitted.value = number
  notice.value = ''
  refreshed.value = !!reopen
  const result = await run((signal) => getPatientTrace(props.file, props.batch, number, signal))
  if (!result || result !== data.value) return
  if (result.detail.voided_at) emit('voided', result.detail)
  if (!reopen) return
  const sheet = result.trace.sheets.find((s) => s.sheet_id === reopen)
  if (sheet && canBrowse(sheet)) selected.value = sheet
  else notice.value = '记录已更新，原工作表当前没有可浏览的匹配记录。'
}
function expired() {
  const id = selected.value?.sheet_id
  if (!id) return
  if (!refreshed.value) {
    void search(submitted.value, id)
    return
  }
  // 新首游标也失效时退出明细，避免在持续导入期间循环重查。
  selected.value = undefined
  clear()
  notice.value = '文件仍在更新，请稍后重新查询。'
}
</script>

<template>
  <RawGrid
    v-if="selected && selected.first_cursor && selected.matched_count"
    :key="selected.sheet_id"
    :id="selected.sheet_id"
    :file="file"
    :refresh-key="0"
    :patient="{
      number: submitted,
      firstCursor: selected.first_cursor,
      count: selected.matched_count,
    }"
    @change="selected = undefined"
    @expired="expired"
    @loaded="refreshed = false"
  />
  <template v-else>
    <form class="line pad" autocomplete="off" @submit.prevent="search(draft)">
      <label for="ods-patient-no">脱敏患者编号</label>
      <input
        id="ods-patient-no"
        v-model="draft"
        autocomplete="off"
        spellcheck="false"
        placeholder="请输入脱敏患者编号"
      />
      <ElButton type="primary" native-type="submit" :disabled="!draft.trim()" :loading="busy"
        >查询</ElButton
      >
      <ElButton @click="reset">重置</ElButton>
    </form>
    <div v-if="notice" class="notice" role="status">{{ notice }}</div>
    <ReadState :loading="loading" :error="error" @retry="search(submitted)">
      <template v-if="trace">
        <div class="spread pad summary">
          <h2>患者编号 {{ submitted }}</h2>
          <span
            >共 {{ num(trace.domains.length) }} 个数据域，{{
              num(trace.matched_total)
            }}
            条原始记录</span
          >
        </div>
        <div v-if="!trace.complete || trace.warnings.length" class="notice" role="status">
          <div v-if="!trace.complete">统计不完整，仅含当前已保存且可查询的记录。</div>
          <div v-for="(warning, i) in trace.warnings" :key="i">{{ warning }}</div>
        </div>
        <div v-if="trace.complete && trace.matched_total === 0" role="status" class="feedback">
          当前文件未找到该患者的匹配记录
        </div>
        <div v-if="trace.sheets.length" class="scroll" tabindex="0" aria-label="患者工作表统计">
          <table>
            <thead>
              <tr>
                <th>工作表</th>
                <th>数据域</th>
                <th class="num">患者记录数</th>
                <th class="end">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="sheet in trace.sheets" :key="sheet.sheet_id">
                <td class="wrap">
                  {{ sheet.sheet_no }} · {{ sheet.sheet_name }}
                  <small v-if="!sheet.queryable">{{ sheet.reason }}</small>
                </td>
                <td class="wrap">
                  {{ sheet.data_domain ?? '—' }}
                  <small v-if="domainNotes.has(sheet.sheet_id)">{{
                    domainNotes.get(sheet.sheet_id)
                  }}</small>
                </td>
                <td class="num">
                  {{ sheet.matched_count === null ? '—' : num(sheet.matched_count) }}
                </td>
                <td class="end">
                  <ElButton link type="primary" :disabled="!canBrowse(sheet)" @click="browse(sheet)"
                    >浏览</ElButton
                  >
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
      <div v-else-if="!notice" class="feedback">输入脱敏患者编号，查询当前文件中的原始记录</div>
    </ReadState>
  </template>
</template>

<style scoped lang="scss">
#ods-patient-no {
  width: min(100%, 280px);
}
.summary {
  padding-top: 0;
}
h2 {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.notice {
  overflow-wrap: anywhere;
}
</style>
