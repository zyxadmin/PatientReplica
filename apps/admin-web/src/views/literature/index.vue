<script setup lang="ts">
import { computed, ref, nextTick } from 'vue'
import { ElButton, ElIcon, ElInput, ElSelect, ElOption } from 'element-plus'
import { ArrowDown, Search, Collection, Connection, RefreshLeft } from '@element-plus/icons-vue'
import 'element-plus/es/components/select/style/css'
import 'element-plus/es/components/input/style/css'
import { useAuthStore } from '@/stores/useAuthStore'
import { types } from '@/api/literature'
import { preview } from './filters'
import { useSearch } from './useSearch'
import WordPreview from './WordPreview.vue'
import DiseaseDrawer from './DiseaseDrawer.vue'
import SearchResults from './SearchResults.vue'

const auth = useAuthStore()
const {
  filters: f,
  disease,
  prepared,
  options,
  sourceId,
  source,
  readError,
  loading,
  busy,
  blocked,
  seconds,
  error,
  refresh,
  reset,
  total,
  page,
  position,
  size,
  loop,
  restart,
  changed,
  hasNext,
  count,
  list,
} = useSearch()
const expanded = ref(false)
const managing = ref(false)
const keywords = computed(() => [
  ...(f.temporary ? preview(f.terms) : (disease.value?.keywords ?? [])),
  ...preview(f.extra),
])
const allowed = computed(() =>
  types.filter((t) => source.value?.capabilities.publication_types.includes(t)),
)
const searchText = ref('')
const choices = computed(() =>
  options.value?.diseases.filter((row) =>
    [row.name_zh, row.name_en, ...(row.aliases.zh ?? []), ...(row.aliases.en ?? [])].some((name) =>
      name?.toLowerCase().includes(searchText.value.toLowerCase().trim()),
    ),
  ),
)
const summary = computed(() =>
  [
    f.temporary ? '临时词' : disease.value?.name_zh,
    f.from && f.from + '–' + f.to,
    f.english && '英文',
    ...f.publications,
    f.med && 'MED',
    f.open && '开放获取',
    f.full && '站内全文',
    f.extra.trim() && '含附加词',
    '排除撤稿',
  ]
    .filter(Boolean)
    .join(' · '),
)
let trigger: globalThis.HTMLElement | null
function manage() {
  if (!auth.canManageDiseases || busy.value || loading.value) return
  trigger =
    globalThis.document.activeElement instanceof globalThis.HTMLElement
      ? globalThis.document.activeElement
      : null
  managing.value = true
}
async function close() {
  managing.value = false
  await nextTick()
  if (globalThis.document.activeElement === globalThis.document.body) trigger?.focus()
  trigger = null
}
function switchMode() {
  f.terms = ''
  f.disease = ''
  searchText.value = ''
}
function changeSource() {
  f.med = false
  f.english = false
  f.publications = []
}
</script>
<template>
  <div class="literature">
    <header>
      <h1>文献检索</h1>
      <ElButton
        v-if="auth.canManageDiseases"
        :icon="Collection"
        :disabled="!!busy || loading"
        @click="manage"
        >病种管理</ElButton
      >
    </header>
    <div v-if="readError" class="panel blank">
      <p role="alert">{{ readError }}</p>
      <ElButton @click="refresh()">重试</ElButton>
    </div>
    <p v-else-if="loading || !options" class="panel blank" role="status">正在读取来源和病种…</p>
    <template v-else>
      <section class="panel basic" aria-label="基本条件">
        <header>
          <h2>基本条件</h2>
          <span class="fixed">始终排除明确撤稿的文献</span>
        </header>
        <p v-if="!options.sources.length" class="warning">
          暂无可用数据源，请联系管理员启用数据源。
        </p>
        <ElSelect
          v-else-if="options.sources.length > 1"
          v-model="sourceId"
          aria-label="数据源"
          placeholder="选择数据源"
          @change="changeSource"
        >
          <ElOption
            v-for="s in options.sources"
            :key="s.id"
            :value="s.id"
            :label="s.name + ' · ' + s.host"
          />
        </ElSelect>
        <div v-if="source" role="group" aria-label="接收方" class="receiver">
          <ElIcon><Connection /></ElIcon><span>接收方</span><strong>{{ source.name }}</strong>
          <code>{{ source.host }}</code><strong v-if="!source.is_default" class="warning"
            >非默认地址</strong
          >
        </div>
        <div class="grid">
          <div class="item">
            <div class="pair">
              <strong>{{ f.temporary ? '临时词' : '病种' }}</strong><label
                ><input
                  v-model="f.temporary"
                  type="checkbox"
                  @change="switchMode"
                />临时词模式</label
              >
            </div>
            <ElInput
              v-if="f.temporary"
              v-model="f.terms"
              type="textarea"
              :rows="2"
              aria-label="临时词"
              autocomplete="off"
              :spellcheck="false"
              placeholder="每行一个公开医学短语，最多 5 条"
            />
            <ElSelect
              v-else
              v-model="f.disease"
              filterable
              clearable
              :filter-method="(text) => (searchText = text)"
              autocomplete="off"
              aria-label="病种"
              placeholder="搜索中文名、英文名或别名"
              @visible-change="
                (open) => {
                  if (!open) searchText = ''
                }
              "
            >
              <ElOption v-for="row in choices" :key="row.id" :value="row.id" :label="row.name_zh" />
            </ElSelect>
            <small v-if="!options.diseases.length">暂无可用病种，可改用临时词</small>
          </div>
          <div role="group" aria-label="语言" class="item">
            <strong>语言</strong>
            <div class="checks">
              <label
                ><input
                  type="radio"
                  name="language"
                  :value="false"
                  v-model="f.english"
                />不限</label
              >
              <label v-if="source?.capabilities.languages.includes('eng')"
                ><input type="radio" name="language" :value="true" v-model="f.english" />英文</label
              >
            </div>
          </div>
          <div class="item">
            <strong>发表年份</strong>
            <div class="range">
              <ElInput
                v-model="f.from"
                aria-label="起始年份"
                inputmode="numeric"
                autocomplete="off"
                placeholder="起始年份"
              />
              至
              <ElInput
                v-model="f.to"
                aria-label="结束年份"
                inputmode="numeric"
                autocomplete="off"
                placeholder="结束年份"
              />
            </div>
          </div>
        </div>
        <WordPreview :words="keywords" />
        <p class="privacy" role="note" aria-label="外发提醒">
          仅输入公开医学短语，请勿包含患者信息或业务资料。来源可能记录查询，请在提交前核对接收方和外发词。
        </p>
      </section>
      <section class="panel extra" aria-label="更多条件">
        <ElButton
          text
          :aria-expanded="expanded"
          aria-controls="advanced"
          @click="expanded = !expanded"
          >更多条件<ElIcon :class="{ up: expanded }"><ArrowDown /></ElIcon
        ></ElButton>
        <div id="advanced" v-show="expanded" class="advanced">
          <div role="group" aria-label="文献类型" class="item">
            <strong>文献类型</strong>
            <div class="checks">
              <label
                ><input
                  type="checkbox"
                  :checked="!f.publications.length"
                  @change="f.publications = []"
                />不限</label
              >
              <label v-for="t in allowed" :key="t"
                ><input type="checkbox" v-model="f.publications" :value="t" />{{ t }}</label
              >
            </div>
          </div>
          <div class="columns">
            <div class="item" role="group" aria-label="内部来源">
              <strong>内部来源</strong>
              <div class="checks">
                <label
                  ><input type="radio" v-model="f.med" :value="false" name="internal" />不限</label
                >
                <label v-if="source?.capabilities.sources.includes('MED')"
                  ><input type="radio" name="internal" :value="true" v-model="f.med" />MED</label
                >
              </div>
            </div>
            <div class="item">
              <strong>可访问性</strong>
              <div class="checks">
                <label><input type="checkbox" v-model="f.open" />开放获取</label>
                <label><input type="checkbox" v-model="f.full" />Europe PMC 站内全文</label>
              </div>
            </div>
          </div>
          <div class="item" role="group" aria-label="许可">
            <strong>许可 · 不限</strong>
            <p>精确许可筛选尚未核实。开放获取或站内有全文不代表允许商用，使用前请核对原始许可。</p>
          </div>
          <div class="item">
            <strong>附加词</strong
            ><ElInput
              v-model="f.extra"
              type="textarea"
              :rows="2"
              autocomplete="off"
              :spellcheck="false"
              aria-label="附加词"
              placeholder="选填，每行一个短语，最多 5 条。组内任一匹配，与病种词同时满足"
            />
          </div>
        </div>
      </section>
      <div class="actions">
        <ElButton :icon="RefreshLeft" @click="reset">重置</ElButton
        ><ElButton
          type="primary"
          :icon="Search"
          :loading="busy === 'count'"
          :disabled="blocked || !prepared.input"
          @click="count"
          >查询数量</ElButton
        >
      </div>
      <p v-if="error || prepared.issue || seconds" role="alert" class="warning panel">
        {{ seconds ? '来源请求频繁，请等待 ' + seconds + ' 秒后重试' : error || prepared.issue }}
      </p>
      <SearchResults
        v-if="total && source"
        :total="total"
        :page="page"
        :position="position"
        :size="size"
        :loop="loop"
        :restart="restart"
        :changed="changed"
        :has-next="hasNext"
        :busy="busy"
        :blocked="blocked"
        :source="source"
        :summary="summary"
        @list="list"
        @count="count"
      />
    </template>
    <DiseaseDrawer v-if="managing && auth.canManageDiseases" @refresh="refresh()" @close="close" />
  </div>
</template>
<style scoped lang="scss">
.literature,
.basic,
.advanced,
.item {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: var(--section-gap);
}
header,
.receiver,
.pair,
.checks,
.range,
.columns,
.actions,
.blank,
label {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
header,
.pair {
  justify-content: space-between;
}
.item {
  align-content: start;
  gap: 8px;
}
.item strong {
  font-weight: 500;
}
.receiver {
  padding: 10px 12px;
  background: var(--bg-subtle);
  border-radius: var(--radius-control);
  color: var(--text-secondary);
  overflow-wrap: anywhere;
}
.receiver .el-icon {
  color: var(--color-action);
  font-size: 18px;
}
.receiver strong:not(.warning) {
  color: var(--text-primary);
}
.grid {
  display: grid;
  grid-template-columns: minmax(0, 1.5fr) minmax(128px, 0.7fr) minmax(225px, 1fr);
  gap: 20px;
}
.privacy,
.fixed,
small,
.advanced p {
  font-size: 13px;
  color: var(--text-secondary);
}
.fixed {
  color: var(--color-action);
}
.warning {
  color: var(--status-warning-text);
}
input {
  margin: 0;
  width: 16px;
  height: 16px;
  accent-color: var(--color-action);
}
label {
  gap: 6px;
  cursor: pointer;
  font-size: 14px;
  min-height: 24px;
}
.checks {
  gap: 8px 20px;
  min-height: 32px;
}
.range {
  flex-wrap: nowrap;
  font-size: 13px;
}
.range :deep(.el-input) {
  flex: 1;
  min-width: 0;
}
.extra {
  padding-block: 8px;
}
.extra > .el-button {
  padding-inline: 0;
  font-size: 15px;
  font-weight: 600;
}
.extra .el-icon {
  margin-left: 8px;
}
.up {
  transform: rotate(180deg);
}
.advanced {
  padding-block: 12px;
}
.columns {
  gap: 16px 48px;
}
.actions {
  justify-content: flex-end;
}
.actions .el-button {
  margin: 0;
}
.blank {
  padding: 40px 16px;
  justify-content: center;
}
@media (max-width: 1020px) {
  .grid {
    grid-template-columns: minmax(128px, 0.7fr) minmax(220px, 1fr);
    gap: 12px;
  }
  .grid > .item:first-child {
    grid-column: 1/-1;
  }
}
@media (max-width: 600px) {
  .grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
