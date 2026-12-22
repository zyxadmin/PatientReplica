<script setup lang="ts">
import { ref, useTemplateRef } from 'vue'
import { ElButton, ElSelect, ElOption } from 'element-plus'
import { Refresh, ArrowLeft, ArrowRight } from '@element-plus/icons-vue'
import { useAuthStore } from '@/stores/useAuthStore'
import { formatTime } from '@/utils/localTime'
import { useLogs } from './useLogs'
import LogOverview from './LogOverview.vue'
import LogFilters from './LogFilters.vue'
import LogResult from './LogResult.vue'
import LogDetailDialog from './LogDetailDialog.vue'

const auth = useAuthStore()
const {
  page,
  pageSize,
  pages,
  result,
  filtered,
  summary,
  names,
  definitions,
  load,
  query,
  refresh,
  loadDefinitions,
  loadSummary,
  loading,
  error,
  summaryEmpty,
  summaryError,
  refreshSummary,
  requestedAt,
  summaryLoading,
  definitionError,
  definitionsLoading,
} = useLogs()
const form = useTemplateRef('form')
const selected = ref('')
let trigger: globalThis.HTMLElement | undefined
function show(id: string, event: globalThis.MouseEvent) {
  if (event.currentTarget instanceof globalThis.HTMLElement) trigger = event.currentTarget
  selected.value = id
}
function close() {
  selected.value = ''
  trigger?.focus()
  trigger = undefined
}
function reset() {
  pageSize.value = 20
  void query({})
}
</script>
<template>
  <div v-if="auth.user" class="logs">
    <header>
      <h1>操作日志</h1>
      <ElButton :icon="Refresh" title="刷新统计和日志列表" @click="refresh">刷新</ElButton>
    </header>
    <LogOverview
      v-if="summary || summaryEmpty"
      :summary="summary"
      :requested-at="requestedAt"
      :loading="summaryLoading"
      :failed="!!summaryError"
      @refresh="refreshSummary"
    />
    <div v-else-if="!summaryError" class="panel notice" role="status">正在加载全局统计…</div>
    <div class="panel notice" v-if="summaryError" role="alert">
      {{ summary || summaryEmpty ? '统计刷新失败，已保留上次结果' : '操作统计加载失败' }}，{{
        summaryError
      }}
      <ElButton @click="loadSummary">重试</ElButton>
    </div>
    <section class="panel results" aria-label="操作日志列表">
      <LogFilters
        ref="form"
        :definitions="definitions"
        :modules="names.modules"
        :loading="loading"
        :pending="definitionsLoading"
        :error="definitionError"
        @retry="loadDefinitions"
        @search="query"
        @reset="reset"
      />
      <div class="scroll" tabindex="0" aria-label="操作日志列表，可横向滚动">
        <table :aria-busy="loading">
          <thead>
            <tr>
              <th>操作时间（本地）</th>
              <th>操作人</th>
              <th>IP 地址</th>
              <th>操作模块</th>
              <th>操作行为</th>
              <th>操作结果</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody v-if="!loading && !error">
            <tr v-for="row in result?.items" :key="row.id">
              <td>
                <time :datetime="row.created_at">{{ formatTime(row.created_at) }}</time>
              </td>
              <td>
                <strong>{{ row.operator_name }}</strong>
              </td>
              <td>
                <code v-if="row.ip_address">{{ row.ip_address }}</code><span v-else>未知</span>
              </td>
              <td>{{ names.module(row.module) }}</td>
              <td>{{ names.action(row.action) }}</td>
              <td><LogResult :success="row.success" /></td>
              <td><button @click="show(row.id, $event)">详情</button></td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-if="loading" class="feedback" role="status">
        {{ result ? '正在刷新…' : '正在加载操作日志…' }}
      </div>
      <div v-else-if="error" class="feedback" role="alert">
        <p>查询失败，{{ error }}</p>
        <ElButton @click="load(page)">重试</ElButton>
      </div>
      <div v-else-if="!result?.items.length" class="feedback" role="status">
        <p>{{ filtered ? '未找到匹配的操作日志' : '暂无操作日志' }}</p>
        <ElButton v-if="filtered" @click="form?.reset()">重置筛选</ElButton>
      </div>
      <footer v-if="!error" class="num-tabular">
        <span>{{ filtered ? '匹配' : '共' }} {{ loading ? '—' : (result?.total ?? '—') }} 条</span>
        <ElSelect class="size" v-model="pageSize" aria-label="每页条数" @change="load(1)">
          <ElOption
            v-for="size in [10, 20, 50, 100]"
            :key="size"
            :value="size"
            :label="size + ' 条 / 页'"
          />
        </ElSelect>
        <div class="pager">
          <ElButton
            aria-label="上一页"
            :icon="ArrowLeft"
            :disabled="loading || page <= 1"
            @click="load(page - 1)"
          />
          <span>第 {{ page }} 页 / {{ loading ? '—' : pages }}</span>
          <ElButton
            aria-label="下一页"
            :icon="ArrowRight"
            :disabled="loading || page >= pages"
            @click="load(page + 1)"
          />
        </div>
      </footer>
    </section>
    <LogDetailDialog v-if="selected" :id="selected" :names="names" @closed="close" />
  </div>
</template>
<style scoped lang="scss">
.logs {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: var(--section-gap);
  container-type: inline-size;
}
header,
footer,
.pager,
.notice,
.feedback {
  display: flex;
  align-items: center;
  gap: 12px;
}
header {
  justify-content: space-between;
}
footer,
.feedback,
.notice {
  color: var(--text-secondary);
  font-size: 13px;
}
.notice {
  flex-wrap: wrap;
}
.logs :deep(.el-button) {
  min-height: 36px;
}
.logs :deep(.el-button + .el-button) {
  margin-left: 0;
}
.logs :deep(.el-select__wrapper) {
  min-height: 36px;
}
.logs :deep(.el-input__wrapper) {
  background: var(--bg-row-hover);
  min-height: 36px;
}
.results {
  padding: 0;
  overflow: hidden;
  min-width: 0;
}
.scroll {
  overflow: auto;
}
table {
  width: 100%;
  min-width: 860px;
  border-collapse: separate;
  border-spacing: 0;
  table-layout: fixed;
  text-align: left;
}
th,
td {
  padding: 8px 12px;
  overflow-wrap: anywhere;
  &:first-child {
    width: 20%;
    padding-left: var(--card-padding);
  }
  &:nth-child(2) {
    width: 12%;
  }
  &:nth-child(3) {
    width: 20%;
  }
  &:nth-child(6) {
    width: 96px;
  }
  &:last-child {
    width: 76px;
    padding-right: var(--card-padding);
    text-align: right;
    position: sticky;
    right: 0;
  }
}
th {
  background: var(--bg-row-hover);
  height: var(--table-header-height);
  font-weight: 500;
  color: var(--text-secondary);
  font-size: 12px;
}
td {
  height: var(--table-row-height);
  background: var(--bg-surface);
  font-size: 13px;
  border-top: 1px solid var(--border-subtle);
}
tr:hover td {
  background: var(--bg-row-hover);
}
strong {
  font-weight: 600;
  color: var(--text-primary);
}
td button {
  background: transparent;
  border: none;
  padding: 6px 0;
  font: 500 14px var(--font-ui);
  color: var(--color-action);
  cursor: pointer;
  &:hover {
    text-decoration: underline;
    color: var(--color-action-hover);
  }
}
.feedback {
  min-height: 180px;
  justify-content: center;
  flex-direction: column;
  padding: 16px;
}
footer {
  flex-wrap: wrap;
  padding: 12px var(--card-padding);
  border-top: 1px solid var(--border-default);
}
.size {
  width: 122px;
}
.pager {
  margin-left: auto;
  :deep(.el-button) {
    padding: 0;
    width: 32px;
    min-height: 32px;
  }
}
@container (max-width:860px) {
  th:last-child,
  td:last-child {
    border-left: 1px solid var(--border-default);
  }
}
@container (max-width:480px) {
  footer,
  .pager {
    justify-content: space-between;
  }
  .pager {
    width: 100%;
  }
  header {
    align-items: flex-start;
  }
}
</style>
