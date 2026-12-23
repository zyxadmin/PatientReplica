<script setup lang="ts">
import { ref, onBeforeUnmount, useTemplateRef, watch } from 'vue'
import {
  ElButton,
  ElConfigProvider,
  ElIcon,
  ElInput,
  ElAutocomplete,
  ElSelect,
  ElOption,
  ElMessage,
} from 'element-plus'
import 'element-plus/es/components/autocomplete/style/css'
import 'element-plus/es/components/input/style/css'
import 'element-plus/es/components/select/style/css'
import 'element-plus/es/components/message/style/css'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import {
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  Plus,
  Search,
  RefreshLeft,
  OfficeBuilding,
  PriceTag,
  StarFilled,
  Location,
  SwitchButton,
  Tickets,
  EditPen,
  Lock,
  FirstAidKit,
  House,
  Sunny,
  Aim,
  DataAnalysis,
  HomeFilled,
} from '@element-plus/icons-vue'
import AppDialog from '@/components/common/AppDialog.vue'
import { useAuthStore } from '@/stores/useAuthStore'
import { setInstitutionStatus, type InstitutionRow } from '@/api/medicalInstitutions'
import { sizes, useInstitutions } from './useInstitutions'
import {
  grade,
  grades,
  types,
  locationOf,
  formatTime,
  writeError,
  disabledMessage,
} from './institution'
import InstitutionOverview from './InstitutionOverview.vue'
import { regions } from './regions'
import InstitutionDetail from './InstitutionDetail.vue'
import InstitutionEditor from './InstitutionEditor.vue'
import InstitutionStatus from './InstitutionStatus.vue'

const auth = useAuthStore()
const {
  draft,
  expanded,
  invalid,
  advancedCount,
  filtered,
  page,
  size,
  result,
  pages,
  loading,
  error,
  load,
  navigate,
  search,
  reset,
} = useInstitutions()
const overview = useTemplateRef('overview')
const symbols = {
  1: OfficeBuilding,
  2: FirstAidKit,
  3: Sunny,
  4: House,
  5: HomeFilled,
  6: Aim,
  7: FirstAidKit,
  8: DataAnalysis,
  99: OfficeBuilding,
}
const provinces = Object.keys(regions)
const cities = [...new Set(Object.values(regions).flat())]
function suggestions(names: string[], text: string) {
  return names.filter((value) => value.includes(text.trim())).map((value) => ({ value }))
}
function suggestProvinces(text: string) {
  return suggestions(provinces, text)
}
function suggestCities(text: string) {
  return suggestions(
    Object.hasOwn(regions, draft.value.province) ? regions[draft.value.province]! : cities,
    text,
  )
}
function reloadStatus() {
  load()
  overview.value?.refreshCounts()
}
const detailId = ref('')
const editor = ref<{ id?: string }>()
const selected = ref<InstitutionRow>()
const confirming = ref(false)
const pending = ref(false)
const failure = ref('')
const list = useTemplateRef('list')
let focusKey = ''
// 刷新会重建按钮，等列表与弹层都就绪后再定位原行。
function refreshRow(action: 'edit' | 'status', id: string) {
  focusKey = action + '-' + id
  if (action === 'status') reloadStatus()
  else load()
}
watch(
  [loading, editor, selected],
  () => {
    if (!focusKey || loading.value || editor.value || selected.value) return
    const target = list.value?.querySelector<globalThis.HTMLButtonElement>(
      '[data-action="' + focusKey + '"]:enabled',
    )
    focusKey = ''
    if (target) target.focus()
    else list.value?.focus()
  },
  { flush: 'post' },
)
const lifetime = new AbortController()
onBeforeUnmount(() => lifetime.abort())
function ask(row: InstitutionRow) {
  selected.value = row
  failure.value = ''
  confirming.value = true
}
async function changeStatus() {
  const row = selected.value
  if (!auth.canChangeInstitutionStatus || !row || pending.value || !confirming.value) return
  pending.value = true
  failure.value = ''
  const status = row.status === 1 ? 0 : 1
  try {
    await auth.authorized((csrf, session) =>
      setInstitutionStatus(
        row.id,
        status,
        csrf,
        globalThis.AbortSignal.any([session, lifetime.signal]),
      ),
    )
    if (lifetime.signal.aborted) return
    confirming.value = false
    ElMessage.success(status ? '医疗机构已启用' : '医疗机构已停用')
    refreshRow('status', row.id)
  } catch (e) {
    if (!lifetime.signal.aborted && auth.user) failure.value = writeError(e)
  } finally {
    pending.value = false
  }
}
function saved(code: string) {
  if (editor.value?.id) {
    ElMessage.success('医疗机构资料已保存')
    refreshRow('edit', editor.value.id)
  } else {
    ElMessage.success('新增成功，机构编码为 ' + code)
    if (!auth.canReadInstitutions) return
    overview.value?.refreshCounts()
    overview.value?.refreshCode()
    navigate(1)
  }
}
</script>
<template>
  <ElConfigProvider v-if="auth.user" :locale="zhCn">
    <div class="institutions">
      <header>
        <h1>医疗机构管理</h1>
        <p>
          {{
            auth.canReadInstitutions
              ? '查看机构资料、医院等级和启停状态'
              : '可登记新机构，保存后请记下机构编码。'
          }}
        </p>
      </header>
      <section v-if="!auth.canReadInstitutions" class="panel section-title">
        <h2>登记新机构</h2>
        <ElButton type="primary" :icon="Plus" @click="editor = {}">新增医疗机构</ElButton>
      </section>
      <InstitutionOverview
        v-else
        ref="overview"
        :can-create="auth.canCreateInstitutions"
        :auto-preview="auth.isAdmin"
      />
      <form
        v-if="auth.canReadInstitutions"
        class="panel filters"
        aria-label="医疗机构筛选"
        autocomplete="off"
        @submit.prevent="search"
      >
        <div class="section-title">
          <h2>筛选条件</h2>
          <button
            type="button"
            class="more"
            aria-controls="mi-extra"
            :aria-expanded="expanded"
            @click="expanded = !expanded"
          >
            {{ expanded ? '收起筛选' : '高级筛选'
            }}<span v-if="advancedCount">{{ advancedCount }}</span
            ><ElIcon><ArrowDown /></ElIcon>
          </button>
        </div>
        <div class="toolbar">
          <div>
            <label for="filter-code">机构编码</label>
            <ElInput
              id="filter-code"
              v-model="draft.institution_code"
              aria-label="机构编码"
              :prefix-icon="Search"
              placeholder="如 MI000001"
              clearable
              maxlength="8"
              @input="invalid = ''"
            />
          </div>
          <div>
            <label for="filter-name">机构名称</label>
            <ElInput
              id="filter-name"
              v-model="draft.institution_name"
              aria-label="机构名称"
              :prefix-icon="OfficeBuilding"
              placeholder="名称关键词"
              clearable
              maxlength="128"
            />
          </div>
          <div id="mi-extra" :class="{ expanded }">
            <div>
              <label for="filter-type">机构类型</label>
              <ElSelect
                id="filter-type"
                v-model="draft.institution_type"
                aria-label="机构类型"
                clearable
                placeholder="全部类型"
              >
                <template #prefix
                  ><ElIcon><PriceTag /></ElIcon
                ></template>
                <ElOption
                  v-for="(label, key) in types"
                  :key="key"
                  :label="label"
                  :value="Number(key)"
                />
              </ElSelect>
            </div>
            <div>
              <label for="filter-grade">医院等级</label>
              <ElSelect
                id="filter-grade"
                v-model="draft.hospital_grade"
                aria-label="医院等级"
                clearable
                placeholder="全部等级"
              >
                <template #prefix
                  ><ElIcon class="star"><StarFilled /></ElIcon
                ></template>
                <ElOption
                  v-for="(label, key) in grades"
                  :key="key"
                  :label="label"
                  :value="Number(key)"
                />
              </ElSelect>
            </div>
            <fieldset>
              <legend>所在地区</legend>
              <div class="region">
                <ElAutocomplete
                  v-model="draft.province"
                  aria-label="省份"
                  :prefix-icon="Location"
                  :fetch-suggestions="suggestProvinces"
                  :debounce="0"
                  placeholder="省份"
                  maxlength="32"
                  clearable
                  @update:model-value="draft.city = ''"
                />
                <ElAutocomplete
                  v-model="draft.city"
                  aria-label="城市"
                  :fetch-suggestions="suggestCities"
                  :debounce="0"
                  placeholder="城市"
                  maxlength="32"
                  clearable
                />
              </div>
            </fieldset>
            <div>
              <label for="filter-status">机构状态</label>
              <ElSelect
                id="filter-status"
                v-model="draft.status"
                aria-label="机构状态"
                placeholder="全部状态"
                clearable
              >
                <template #prefix
                  ><ElIcon><SwitchButton /></ElIcon
                ></template>
                <ElOption :value="1" label="启用" /><ElOption :value="0" label="停用" />
              </ElSelect>
            </div>
          </div>
          <div class="actions">
            <ElButton :icon="RefreshLeft" @click="reset">重置</ElButton>
            <ElButton type="primary" :loading="loading" native-type="submit" :icon="Search"
              >查询</ElButton
            >
          </div>
        </div>
        <p v-if="invalid" role="alert">{{ invalid }}</p>
      </form>
      <section
        v-if="auth.canReadInstitutions"
        ref="list"
        class="panel results"
        tabindex="-1"
        aria-label="医疗机构列表"
      >
        <div class="section-title">
          <h2>医疗机构列表</h2>
          <ElButton
            v-if="auth.canCreateInstitutions"
            type="primary"
            :icon="Plus"
            @click="editor = {}"
            >新增医疗机构</ElButton
          >
        </div>
        <div class="scroll" tabindex="0" aria-label="医疗机构列表，可横向滚动">
          <table :aria-busy="loading">
            <thead>
              <tr>
                <th class="ordinal">序号</th>
                <th class="code">机构编码</th>
                <th>机构名称</th>
                <th class="type">机构类型</th>
                <th class="grade">医院等级</th>
                <th class="place">所在地区</th>
                <th class="person">联系人</th>
                <th class="phone">联系电话</th>
                <th class="status">状态</th>
                <th class="created">创建时间（北京）</th>
                <th class="operation">操作</th>
              </tr>
            </thead>
            <tbody v-if="!loading && !error">
              <tr
                v-for="(row, index) in result?.items"
                :data-type="row.institution_type"
                :key="row.id"
                :class="{ inactive: row.status === 0 }"
              >
                <td class="ordinal num-tabular">
                  {{ String((page - 1) * size + index + 1).padStart(2, '0') }}
                </td>
                <td class="code">
                  <code>{{ row.institution_code }}</code>
                </td>
                <td>
                  <div class="identity">
                    <ElIcon class="symbol" aria-hidden="true"
                      ><component :is="symbols[row.institution_type] ?? OfficeBuilding"
                    /></ElIcon>
                    <strong :title="row.institution_name">{{ row.institution_name || '—' }}</strong>
                  </div>
                  <code class="compact-code">{{ row.institution_code }}</code>
                </td>
                <td>
                  <span class="kind">{{ types[row.institution_type] ?? '未知' }}</span>
                </td>
                <td>
                  <span
                    v-if="row.hospital_grade != null"
                    :class="{ rank: row.hospital_grade !== 10 }"
                  >
                    <ElIcon v-if="row.hospital_grade === 1" aria-hidden="true"
                      ><StarFilled /></ElIcon
                    >{{ grade(row.hospital_grade) }}
                  </span>
                  <template v-else>—</template>
                </td>
                <td>{{ locationOf(row) }}</td>
                <td>{{ row.contact_name || '—' }}</td>
                <td class="num-tabular">{{ row.contact_phone || '—' }}</td>
                <td><InstitutionStatus :status="row.status" /></td>
                <td>
                  <time :datetime="row.created_at">{{ formatTime(row.created_at) }}</time>
                </td>
                <td class="operation">
                  <div class="links">
                    <button @click="detailId = row.id">
                      <ElIcon aria-hidden="true"><Tickets /></ElIcon>详情
                    </button>
                    <button
                      v-if="auth.canUpdateInstitutions"
                      :data-action="'edit-' + row.id"
                      :disabled="row.status === 0"
                      :title="row.status === 0 ? disabledMessage : undefined"
                      @click="editor = { id: row.id }"
                    >
                      <ElIcon aria-hidden="true"
                        ><EditPen v-if="row.status" /><Lock v-else /></ElIcon
                      >编辑
                    </button>
                    <button
                      v-if="auth.canChangeInstitutionStatus"
                      :data-action="'status-' + row.id"
                      :class="{ stop: row.status }"
                      @click="ask(row)"
                    >
                      <ElIcon aria-hidden="true"><SwitchButton /></ElIcon
                      >{{ row.status ? '停用' : '启用' }}
                    </button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-if="loading" class="feedback" role="status">
          {{ result ? '正在刷新…' : '正在加载医疗机构…' }}
        </div>
        <div v-else-if="error" class="feedback" role="alert">
          查询失败，{{ error }}<ElButton @click="load">重试</ElButton>
        </div>
        <div v-else-if="!result?.items.length" class="feedback" role="status">
          {{ filtered ? '未找到匹配的医疗机构' : '暂无医疗机构'
          }}<ElButton v-if="filtered" @click="reset">重置筛选</ElButton>
        </div>
        <footer v-if="!error" class="num-tabular">
          <span
            ><template v-if="!loading && result?.items.length"
              >显示 {{ (page - 1) * size + 1 }}–{{
                (page - 1) * size + result.items.length
              }}
              条，</template
            >共 {{ loading ? '—' : result?.total }} 条</span
          >
          <ElSelect
            class="size"
            aria-label="每页条数"
            :model-value="size"
            @change="navigate(1, $event)"
          >
            <ElOption v-for="n in sizes" :key="n" :value="n" :label="n + ' 条 / 页'" />
          </ElSelect>
          <div class="pager">
            <ElButton
              aria-label="上一页"
              :disabled="loading || page <= 1"
              :icon="ArrowLeft"
              @click="navigate(page - 1)"
            />
            <span>第 {{ page }} 页 / {{ loading ? '—' : pages }}</span>
            <ElButton
              aria-label="下一页"
              :disabled="loading || page >= pages"
              :icon="ArrowRight"
              @click="navigate(page + 1)"
            />
          </div>
        </footer>
      </section>
    </div>
    <InstitutionDetail v-if="detailId" :id="detailId" @closed="detailId = ''" />
    <InstitutionEditor
      v-if="editor && (editor.id ? auth.canUpdateInstitutions : auth.canCreateInstitutions)"
      :id="editor.id"
      @closed="editor = undefined"
      @saved="saved"
      @stale="reloadStatus"
    />
    <AppDialog
      v-if="auth.canChangeInstitutionStatus"
      v-model="confirming"
      :locked="pending"
      :title="selected?.status ? '停用医疗机构' : '启用医疗机构'"
      @closed="selected = undefined"
    >
      <template v-if="selected">
        <p>
          确认{{ selected.status ? '停用' : '启用' }}「{{ selected.institution_name }}」（{{
            selected.institution_code
          }}）？
        </p>
        <p>
          {{
            selected.status
              ? '停用后仍可查看详情，重新启用后才能编辑。'
              : '启用后可以编辑机构资料。'
          }}
        </p>
        <p role="alert" v-if="failure">{{ failure }}</p>
      </template>
      <template #footer>
        <ElButton :disabled="pending" @click="confirming = false">取消</ElButton>
        <ElButton type="primary" :loading="pending" @click="changeStatus">{{
          selected?.status ? '确认停用' : '确认启用'
        }}</ElButton>
      </template>
    </AppDialog>
  </ElConfigProvider>
</template>
<style scoped lang="scss" src="./list.scss"></style>
