<script setup lang="ts">
import { computed, ref, watch, nextTick } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { ElButton, ElInput, ElDrawer } from 'element-plus'
import 'element-plus/es/components/drawer/style/css'
import 'element-plus/es/components/input/style/css'
import AppDialog from '@/components/common/AppDialog.vue'
import AppCallout from '@/components/common/AppCallout.vue'
import { useAuthStore } from '@/stores/useAuthStore'
import type { Source, Changes } from '@/api/literatureSources'
import { endpoint, defaultApi } from './source'

const props = defineProps<{
  source: Source
  saving: boolean
  error: string
  comparison: string
  latest?: Source
  loading: boolean
  readError: string
}>()
const emit = defineEmits<{
  close: []
  save: [config: Changes]
  retry: []
  reset: [latest: Source]
}>()
const auth = useAuthStore()
const visible = ref(true)
const discard = ref(false)
const confirmApi = ref(false)
const problem = ref('')
const field = ref('')
function draftOf(item: Source) {
  return { ...item.config, timeout_seconds: String(item.config.timeout_seconds) }
}
const draft = ref(draftOf(props.source))
const dirty = computed(() => JSON.stringify(draft.value) !== JSON.stringify(draftOf(props.source)))
const blocked = computed(() => !!props.comparison || props.saving || !auth.canEditSources)
const target = computed(() => endpoint(draft.value.api_base_url)?.base)
const newApi = computed(() => !!target.value && target.value !== props.source.config.api_base_url)
const errorText = computed(() => problem.value || props.error)
const form = ref<globalThis.HTMLFormElement>()
const comparisonArea = ref<globalThis.HTMLDivElement>()
watch(
  () => props.comparison,
  async (message) => {
    if (!message) return
    await nextTick()
    comparisonArea.value?.focus()
  },
)
function focus(id: string) {
  field.value = id
  void nextTick(() => form.value?.querySelector<globalThis.HTMLElement>('#source-' + id)?.focus())
}
watch(
  () => props.error,
  (error) => {
    if (error) focus(error.includes('地址') ? (newApi.value ? 'api' : 'site') : 'name')
  },
)
watch(
  () => props.source,
  (item) => {
    draft.value = draftOf(item)
    problem.value = ''
    field.value = ''
    focus('name')
  },
)

onBeforeRouteLeave(
  () =>
    !auth.user ||
    !visible.value ||
    (!props.saving && (!dirty.value || globalThis.confirm('放弃未保存的数据源修改并离开？'))),
)
function abandon() {
  discard.value = false
  visible.value = false
}
function close() {
  if (props.saving) return
  if (dirty.value) discard.value = true
  else visible.value = false
}
function fail(id: string, message: string) {
  problem.value = message
  focus(id)
}
function save(confirmed = false) {
  if (blocked.value || !visible.value || discard.value || (confirmApi.value && !confirmed)) return
  problem.value = ''
  field.value = ''
  const data = draft.value
  const old = props.source.config
  const name = data.name.trim()
  if (!name || /\p{C}/u.test(name) || [...name].length > 100)
    return fail('name', '名称不能为空，最多 100 个字符，不能包含控制字符。')
  if (!endpoint(data.website))
    return fail('site', '官网须为公网 HTTPS 地址，不允许凭据、参数或片段。')
  if (!target.value) return fail('api', 'API 基址须为公网 HTTPS 地址，不允许凭据、参数或片段。')
  if (
    !/^\d+$/.test(data.timeout_seconds) ||
    Number(data.timeout_seconds) < 3 ||
    Number(data.timeout_seconds) > 20
  )
    return fail('timeout', '超时须为 3 至 20 的整数，单位为秒。')
  if ([...data.remark].length > 500) return fail('remark', '备注最多 500 个字符。')
  const changes: Changes = {}
  if (name !== old.name) changes.name = name
  if (data.website !== old.website) changes.website = data.website
  if (data.remark !== old.remark) changes.remark = data.remark
  if (Number(data.timeout_seconds) !== old.timeout_seconds)
    changes.timeout_seconds = Number(data.timeout_seconds)
  if (newApi.value) {
    if (!auth.canChangeSourceApi) return fail('api', '更换接收方还需启停权限。')
    if (!confirmed) {
      confirmApi.value = true
      return
    }
    changes.api_base_url = target.value
  }
  if (!Object.keys(changes).length) return fail('name', '配置没有变化，无需保存。')
  confirmApi.value = false
  emit('save', changes)
}
</script>
<template>
  <ElDrawer
    v-model="visible"
    title="编辑数据源"
    body-class="source-editor-body"
    header-class="source-editor-header"
    append-to-body
    size="min(560px,100vw)"
    :before-close="close"
    :show-close="!saving"
    :close-on-click-modal="false"
    :close-on-press-escape="!saving && !discard && !confirmApi"
    @closed="emit('close')"
  >
    <template #header><h2>编辑数据源</h2></template>
    <div v-if="comparison" ref="comparisonArea" class="comparison" role="alert" tabindex="-1">
      <AppCallout warning>{{ comparison }} 旧草稿已锁定。</AppCallout>
      <p v-if="loading">正在读取最新配置…</p>
      <p v-else-if="readError">{{ readError }} <ElButton @click="emit('retry')">重试</ElButton></p>
      <template v-else-if="latest">
        <h3>最新配置 · v{{ latest.version }} · {{ latest.enabled ? '已启用' : '已停用' }}</h3>
        <p>
          {{ latest.config.name }} · 超时 {{ latest.config.timeout_seconds }} 秒 ·
          {{ latest.config.requests_per_second }} 次/秒
        </p>
        <p>官网 · {{ endpoint(latest.config.website)?.base ?? '地址无效' }}</p>
        <p>API · {{ endpoint(latest.config.api_base_url)?.base ?? '地址无效' }}</p>
        <p>备注 · {{ latest.config.remark || '无' }}</p>
        <ElButton @click="emit('reset', latest)">使用最新配置</ElButton>
      </template>
      <p v-else>该数据源已不存在，请关闭抽屉。</p>
      <h3>原草稿 · v{{ source.version }}</h3>
    </div>
    <form ref="form" autocomplete="off" @submit.prevent="save()">
      <section class="panel" aria-labelledby="source-basic">
        <h3 id="source-basic">基本信息</h3>
        <div class="pair">
          <div>
            <label for="source-name">名称</label
            ><ElInput
              id="source-name"
              v-model="draft.name"
              :readonly="blocked"
              aria-required="true"
              :aria-invalid="field === 'name'"
            />
          </div>
          <div>
            <label for="source-type">类型</label
            ><ElInput id="source-type" model-value="Europe PMC" readonly />
          </div>
        </div>
        <div>
          <label for="source-site">官网</label
          ><ElInput
            id="source-site"
            v-model="draft.website"
            :readonly="blocked"
            :aria-invalid="field === 'site'"
            aria-required="true"
          />
          <small>仅作外部链接。请使用不含凭据、参数或片段的公网 HTTPS 地址。</small>
        </div>
        <div>
          <label for="source-remark">备注</label
          ><ElInput
            id="source-remark"
            v-model="draft.remark"
            type="textarea"
            :rows="2"
            maxlength="500"
            show-word-limit
            :readonly="blocked"
            placeholder="请勿填写密钥或患者信息"
          />
        </div>
      </section>
      <section class="panel" aria-labelledby="source-request">
        <h3 id="source-request">请求配置</h3>
        <div>
          <label for="source-api">API 基址</label
          ><ElInput
            id="source-api"
            v-model="draft.api_base_url"
            :readonly="blocked || !auth.canChangeSourceApi"
            aria-required="true"
            :aria-invalid="field === 'api'"
          />
          <small v-if="!auth.canChangeSourceApi">更换地址需要编辑和启停权限。</small>
          <small v-else>仅支持公网 HTTPS 域名、443 端口和无参数的规范路径。</small>
          <p v-if="target" class="receiver">
            接收方 · {{ target }} <strong v-if="target !== defaultApi">非默认来源</strong>
          </p>
        </div>
        <AppCallout v-if="newApi" warning
          >保存新地址将停用数据源。请重新测试并手动启用。</AppCallout
        >
        <div class="pair">
          <div>
            <label for="source-timeout">超时（秒）</label
            ><ElInput
              id="source-timeout"
              v-model="draft.timeout_seconds"
              :readonly="blocked"
              inputmode="numeric"
              aria-required="true"
              :aria-invalid="field === 'timeout'"
            /><small>3–20 秒，填写整数</small>
          </div>
          <div>
            <label for="source-rate">限频（次/秒）</label
            ><ElInput id="source-rate" :model-value="draft.requests_per_second" readonly /><small
              >当前上限固定为 1 次/秒</small
            >
          </div>
        </div>
        <small>每次修改都会使旧测试结果失效。保存后可从列表测试连接。</small>
      </section>
    </form>
    <template #footer>
      <p v-if="errorText" role="alert" class="error">{{ errorText }}</p>
      <ElButton :disabled="saving" @click="close">取消</ElButton>
      <ElButton type="primary" :loading="saving" :disabled="blocked" @click="save()">保存</ElButton>
    </template>
  </ElDrawer>
  <AppDialog v-model="discard" title="放弃修改">
    未保存的修改将丢失，确定离开编辑吗？
    <template #footer>
      <ElButton @click="discard = false">继续编辑</ElButton>
      <ElButton type="danger" @click="abandon">放弃修改</ElButton>
    </template>
  </AppDialog>
  <AppDialog v-model="confirmApi" title="更换 API 接收方">
    <p class="receiver">{{ target }}</p>
    <AppCallout warning
      >保存后将停用数据源，旧测试结果失效。请确认接收方可信，重新测试后手动启用。</AppCallout
    >
    <template #footer>
      <ElButton @click="confirmApi = false">取消</ElButton>
      <ElButton type="primary" @click="save(true)">确认保存</ElButton>
    </template>
  </AppDialog>
</template>
<style scoped lang="scss">
form,
.panel,
.comparison {
  display: grid;
  gap: 16px;
  grid-template-columns: minmax(0, 1fr);
}
h3 {
  font-size: 15px;
  color: var(--text-primary);
  margin: 0;
}
:global(.el-drawer__header.source-editor-header) {
  margin-bottom: 0;
  padding-bottom: 16px;
}
:global(.el-drawer__body.source-editor-body) {
  background: var(--bg-canvas);
  padding: 16px;
}
.panel {
  min-width: 0;
  padding: 16px;
}
.pair {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}
label,
small {
  display: block;
  font-size: 13px;
}
label {
  margin-bottom: 6px;
  font-weight: 500;
}
small {
  color: var(--text-secondary);
  margin-top: 6px;
}
.receiver,
.comparison {
  overflow-wrap: anywhere;
  padding: 10px 12px;
  background: var(--bg-subtle);
  border-radius: var(--radius-control);
  font-size: 13px;
  margin: 8px 0;
}
.receiver strong {
  color: var(--status-warning-text);
}
.comparison {
  gap: 8px;
  margin-bottom: 16px;
}
.error {
  color: var(--status-danger-text);
  font-size: 13px;
  text-align: left;
  margin-bottom: 8px;
}
@media (max-width: 520px) {
  :global(.el-drawer__body.source-editor-body) {
    padding: 12px;
  }
  .pair {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
