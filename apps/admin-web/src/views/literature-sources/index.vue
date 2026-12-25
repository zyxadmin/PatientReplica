<script setup lang="ts">
import { computed, ref, shallowRef, nextTick } from 'vue'
import { ElButton, ElIcon } from 'element-plus'
import { Refresh, Link, Connection } from '@element-plus/icons-vue'
import AppDialog from '@/components/common/AppDialog.vue'
import AppCallout from '@/components/common/AppCallout.vue'
import SystemActionButton from '@/components/common/SystemActionButton.vue'
import { useAuthStore } from '@/stores/useAuthStore'
import type { Source, Changes } from '@/api/literatureSources'
import { formatTime } from '@/utils/localTime'
import SourceEditor from './SourceEditor.vue'
import { useSources } from './useSources'
import { canEnable, endpoint, defaultApi, testLabel } from './source'

const auth = useAuthStore()
const {
  items,
  loading,
  readError,
  notice,
  feedback,
  busy,
  editing,
  comparison,
  editError,
  now,
  remaining,
  load,
  edit,
  perform,
} = useSources()
const actions = computed(
  () => auth.canEditSources || auth.canTestSources || auth.canChangeSourceStatus,
)
const selected = shallowRef<Source>()
const confirming = ref(false)
const locked = computed(() => loading.value || !!busy.value)
let trigger: globalThis.HTMLElement | null
function remember() {
  trigger =
    globalThis.document.activeElement instanceof globalThis.HTMLElement
      ? globalThis.document.activeElement
      : null
}
async function restoreFocus() {
  await nextTick()
  trigger?.focus()
  trigger = null
}
function startEdit(item: Source) {
  if (locked.value || confirming.value || editing.value || !auth.canEditSources) return
  remember()
  edit(item)
}
function closeEdit() {
  edit()
  void restoreFocus()
}
async function save(config: Changes) {
  if (!editing.value) return
  await perform(editing.value, { kind: 'edit', config })
  if (!editing.value) await restoreFocus()
}
function choose(item: Source) {
  if (locked.value || confirming.value || editing.value || !auth.canChangeSourceStatus) return
  remember()
  selected.value = item
  confirming.value = true
}
async function changeStatus() {
  const item = selected.value
  if (!item || !confirming.value || locked.value) return
  await perform(item, { kind: 'status', enabled: !item.enabled })
  confirming.value = false
}
function refresh() {
  notice.value = ''
  feedback.value = ''
  void load()
}
</script>
<template>
  <div class="sources">
    <header>
      <h1>数据源管理</h1>
      <ElButton
        v-if="!readError"
        :icon="Refresh"
        :loading="loading"
        :disabled="locked || !!editing || confirming"
        @click="refresh"
        >刷新</ElButton
      >
    </header>
    <section class="panel" aria-label="文献数据源">
      <AppCallout v-if="notice" warning role="alert">{{ notice }}</AppCallout>
      <p v-if="feedback" role="status" class="feedback">{{ feedback }}</p>
      <div v-if="readError" class="empty">
        <p role="alert">{{ readError }}</p>
        <ElButton @click="load">重试</ElButton>
      </div>
      <div v-else-if="loading" role="status" class="empty">
        {{ items.length ? '正在刷新…' : '正在加载数据源…' }}
      </div>
      <p v-else-if="!items.length" class="empty">暂无数据源</p>
      <template v-else>
        <div class="scroll">
          <table aria-label="数据源配置">
            <thead>
              <tr>
                <th>名称 / 类型</th>
                <th>官网与 API 接收方</th>
                <th class="number">超时</th>
                <th class="number">限频</th>
                <th>状态</th>
                <th>最近测试</th>
                <th v-if="actions">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in items" :key="item.id">
                <td class="identity">
                  <strong>{{ item.config.name }}</strong><small
                    >Europe PMC · v{{ item.version }}</small
                  >
                </td>
                <td data-label="地址" class="addresses">
                  <div>
                    <a
                      v-if="endpoint(item.config.website)"
                      :href="item.config.website"
                      target="_blank"
                      rel="noopener noreferrer"
                      title="在新窗口打开外部官网"
                      >{{ endpoint(item.config.website)?.host }}
                      <ElIcon aria-hidden="true"><Link /></ElIcon><span> 官网</span></a
                    >
                    <span v-else class="warning">官网地址无效</span>
                    <small
                      >API ·
                      {{
                        endpoint(item.config.api_base_url)?.base.slice(8) ?? '地址无效，请编辑修复'
                      }}</small
                    >
                    <small
                      v-if="endpoint(item.config.api_base_url)?.base !== defaultApi"
                      class="warning"
                      >非默认来源</small
                    >
                  </div>
                </td>
                <td class="number num-tabular" data-label="超时">
                  {{ item.config.timeout_seconds }} 秒
                </td>
                <td class="number num-tabular" data-label="限频">
                  {{ item.config.requests_per_second }} 次/秒
                </td>
                <td class="state">
                  <span class="badge" :class="{ enabled: item.enabled }">{{
                    item.enabled ? '已启用' : '已停用'
                  }}</span>
                </td>
                <td data-label="最近测试" class="result">
                  <div aria-live="polite">
                    <span
                      :class="{
                        warning: item.test_state === 'failed',
                        success: canEnable(item, now),
                      }"
                      >{{ testLabel(item, now) }}</span
                    >
                    <template
                      v-if="
                        item.last_test &&
                        (item.test_state === 'success' || item.test_state === 'failed')
                      "
                    >
                      · {{ item.last_test.elapsed_ms }} ms
                      <small
                        ><time>{{ formatTime(item.last_test.tested_at) }}</time></small
                      >
                      <small v-if="canEnable(item, now) && item.last_test.expires_at"
                        >有效至 <time>{{ formatTime(item.last_test.expires_at) }}</time></small
                      >
                    </template>
                    <small v-if="remaining(item)" class="warning" role="alert"
                      >请求受限，{{ remaining(item) }} 秒后可重测</small
                    >
                  </div>
                </td>
                <td v-if="actions" class="operations">
                  <div class="buttons">
                    <SystemActionButton
                      v-if="auth.canEditSources"
                      action="编辑"
                      :disabled="locked"
                      @click="startEdit(item)"
                    />
                    <ElButton
                      v-if="auth.canTestSources"
                      :icon="Connection"
                      :loading="busy === 'test'"
                      :disabled="
                        locked || remaining(item) > 0 || !endpoint(item.config.api_base_url)
                      "
                      @click="perform(item, { kind: 'test' })"
                      >测试连接</ElButton
                    >
                    <SystemActionButton
                      v-if="auth.canChangeSourceStatus"
                      :action="item.enabled ? '停用' : '启用'"
                      :disabled="locked || (!item.enabled && !canEnable(item, now))"
                      @click="choose(item)"
                    />
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-if="!actions" class="hint">当前账号仅可查看配置和测试记录。点击刷新查看最新状态。</p>
        <p v-else class="hint">
          测试连接只向已保存的 API 发送公开词 COPD。当前版本通过连接测试后，可在 15 分钟内启用。
        </p>
      </template>
    </section>
    <SourceEditor
      v-if="editing"
      :source="editing"
      :saving="busy === 'edit'"
      :error="editError"
      :comparison="comparison"
      :latest="items.find((item) => item.id === editing?.id)"
      :loading="loading"
      :read-error="readError"
      @retry="load"
      @reset="edit"
      @save="save"
      @close="closeEdit"
    />
    <AppDialog
      v-if="selected"
      v-model="confirming"
      :title="selected.enabled ? '停用数据源' : '启用数据源'"
      :locked="locked"
      @closed="restoreFocus"
    >
      <p class="target">{{ selected.config.name }} · v{{ selected.version }}</p>
      <p class="target">{{ endpoint(selected.config.api_base_url)?.base ?? 'API 地址无效' }}</p>
      <AppCallout v-if="selected.enabled" warning
        >停用后将停止接受新的文献检索请求。已发出的请求无法撤回。</AppCallout
      >
      <template v-else>
        <AppCallout v-if="!canEnable(selected, now)" warning>测试已过期，请重新测试。</AppCallout>
        <AppCallout v-else-if="endpoint(selected.config.api_base_url)?.base !== defaultApi" warning
          >非默认来源。请确认接收方可信，且兼容 Europe PMC
          的文献标识和检索协议。启用后检索词将发送至该地址。</AppCallout
        >
        <AppCallout v-else>启用后检索词将发送至此接收方。请确认地址正确。</AppCallout>
      </template>
      <template #footer>
        <ElButton :disabled="locked" @click="confirming = false">取消</ElButton>
        <ElButton
          :type="selected.enabled ? 'danger' : 'primary'"
          :loading="busy === 'status'"
          :disabled="locked || (!selected.enabled && !canEnable(selected, now))"
          @click="changeStatus"
          >{{ selected.enabled ? '确认停用' : '确认启用' }}</ElButton
        >
      </template>
    </AppDialog>
  </div>
</template>
<style scoped lang="scss">
.sources {
  container-type: inline-size;
}
header,
.buttons,
.empty {
  display: flex;
  align-items: center;
  gap: 8px;
}
header {
  justify-content: space-between;
  margin-bottom: var(--section-gap);
}
.panel {
  padding: 0;
  overflow: hidden;
}
.callout,
.feedback {
  margin: var(--card-padding);
}
.feedback,
.success {
  color: var(--status-success-text);
}
.empty {
  justify-content: center;
  flex-wrap: wrap;
  padding: 48px var(--card-padding);
}
.scroll {
  overflow: auto;
}
table {
  width: 100%;
  border-spacing: 0;
  text-align: left;
  font-size: 13px;
}
th,
td {
  padding: 12px;
  overflow-wrap: anywhere;
}
th {
  font-weight: 500;
  background: var(--bg-subtle);
  color: var(--text-secondary);
  white-space: nowrap;
}
td {
  padding-block: 20px;
  border-top: 1px solid var(--border-subtle);
}
tr:hover td {
  background: var(--bg-row-hover);
}
th:first-child,
td:first-child {
  padding-left: var(--card-padding);
}
th:last-child,
td:last-child {
  padding-right: var(--card-padding);
}
.identity {
  width: 16%;
}
strong {
  font-size: 14px;
  color: var(--text-primary);
}
.addresses {
  width: 26%;
}
.number {
  text-align: right;
  white-space: nowrap;
}
small {
  display: block;
  font-size: 12px;
  line-height: 18px;
  color: var(--text-secondary);
  margin-top: 4px;
}
.warning {
  color: var(--status-warning-text);
}
.badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
  padding: 2px 9px;
  border-radius: var(--radius-badge);
  font-size: 12px;
  color: var(--status-neutral-text);
  background: var(--status-neutral-bg);
  border: 1px solid var(--status-neutral-border);
  &::before {
    content: '';
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--status-neutral-dot);
  }
  &.enabled {
    color: var(--status-success-text);
    background: var(--status-success-bg);
    border-color: var(--status-success-border);
    &::before {
      background: var(--status-success-dot);
    }
  }
}
.buttons {
  flex-wrap: wrap;
  gap: 6px;
}
.buttons .el-button {
  height: 30px;
  padding: 4px 8px;
  font-size: 13px;
}
.hint {
  padding: 14px var(--card-padding);
  border-top: 1px solid var(--border-default);
  font-size: 13px;
  color: var(--text-secondary);
}
.target {
  overflow-wrap: anywhere;
  margin-bottom: 12px;
}
.target + .callout {
  margin: 0;
}
@container (max-width: 980px) {
  table,
  tbody {
    display: block;
  }
  thead {
    position: absolute;
    clip-path: inset(50%);
    width: 1px;
    height: 1px;
    overflow: hidden;
  }
  tr {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 14px 8px;
    padding: var(--card-padding);
  }
  tr td,
  td:first-child,
  td:last-child {
    padding: 0;
    width: auto;
    border: 0;
    grid-column: 1/-1;
    min-width: 0;
  }
  td[data-label] {
    display: flex;
    gap: 10px;
    text-align: left;
  }
  td[data-label]::before {
    content: attr(data-label);
    min-width: 56px;
    color: var(--text-secondary);
  }
  td.identity:first-child {
    grid-area: 1/1;
  }
  td.state {
    grid-area: 1/2;
  }
  td.addresses {
    width: auto;
  }
  td[data-label] > div {
    min-width: 0;
  }
  .buttons {
    border-top: 1px solid var(--border-subtle);
    padding-top: 12px;
  }
}
</style>
