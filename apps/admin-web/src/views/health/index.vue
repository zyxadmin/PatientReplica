<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { ElButton, ElIcon } from 'element-plus'
import { Refresh, Cpu, Coin } from '@element-plus/icons-vue'
import { getLiveness, getReadiness, LIVE_PATH, READY_PATH } from '@/api/health'
import { RequestError } from '@/utils/request'

const checks = [
  {
    name: '管理服务',
    path: LIVE_PATH,
    icon: Cpu,
    run: getLiveness,
    success: '服务运行正常',
    detail: '管理接口可以响应请求',
  },
  {
    name: '数据库',
    path: READY_PATH,
    icon: Coin,
    run: getReadiness,
    success: '数据库已就绪',
    detail: '连接与查询均已通过检查',
  },
]
type Result = {
  tone: 'success' | 'warning' | 'danger'
  title: string
  detail: string
  status?: number
  requestId?: string
  elapsed: number
}
const results = ref<Record<string, Result>>({})
const isLoading = ref(false)
const updated = ref('')
const controller = new AbortController()
async function probe(check: (typeof checks)[number]): Promise<void> {
  const { signal } = controller
  const start = performance.now()
  const elapsed = () => Math.round(performance.now() - start)
  try {
    const body = await check.run(signal)
    if (signal.aborted) return
    results.value[check.path] = {
      tone: 'success',
      title: check.success,
      detail: check.detail,
      status: 200,
      requestId: body.request_id,
      elapsed: elapsed(),
    }
  } catch (error) {
    if (signal.aborted) return
    const failure = error instanceof RequestError ? error : new RequestError('请重试', 'UNKNOWN')
    const unavailable =
      check.path === READY_PATH && failure.status === 503 && failure.code === 'DATABASE_UNAVAILABLE'
    results.value[check.path] = {
      tone: unavailable ? 'warning' : 'danger',
      title: unavailable ? '数据库未就绪' : '检查失败',
      detail: unavailable ? '数据库未配置或暂时不可用' : failure.message,
      status: failure.status,
      requestId: failure.requestId,
      elapsed: elapsed(),
    }
  }
}

async function refresh(): Promise<void> {
  if (isLoading.value) return
  isLoading.value = true
  updated.value = ''
  results.value = {}
  await Promise.all(checks.map(probe))
  if (controller.signal.aborted) return
  updated.value = new Date().toLocaleTimeString('zh-CN', { hour12: false })
  isLoading.value = false
}
onMounted(refresh)
onBeforeUnmount(() => controller.abort())
</script>

<template>
  <div class="health">
    <div class="toolbar">
      <h1>系统状态</h1>
      <time v-if="updated">上次检查 {{ updated }}</time>
      <ElButton
        type="primary"
        :icon="Refresh"
        :loading="isLoading"
        :disabled="isLoading"
        @click="refresh"
        >{{ isLoading ? '检查中' : '重新检查' }}</ElButton
      >
    </div>
    <div class="checks" aria-live="polite">
      <section v-for="check in checks" :key="check.path" class="panel">
        <div class="heading">
          <ElIcon :size="20"><component :is="check.icon" /></ElIcon>
          <h2>{{ check.name }}</h2>
          <span class="badge" :class="results[check.path]?.tone ?? 'neutral'">{{
            results[check.path]?.title ?? '检查中'
          }}</span>
        </div>
        <p>{{ results[check.path]?.detail ?? '正在等待服务响应…' }}</p>
      </section>
    </div>
    <section class="panel requests">
      <h2>请求详情</h2>
      <div class="scroll" tabindex="0" role="region" aria-label="请求详情">
        <table class="num-tabular">
          <thead>
            <tr>
              <th>接口</th>
              <th>HTTP 状态码</th>
              <th class="number">耗时（ms）</th>
              <th>请求 ID</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="check in checks" :key="check.path">
              <td>
                <code><b>GET</b> {{ check.path }}</code>
              </td>
              <td>{{ results[check.path]?.status ?? '—' }}</td>
              <td class="number">{{ results[check.path]?.elapsed ?? '—' }}</td>
              <td>
                <code>{{ results[check.path]?.requestId ?? '—' }}</code>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>

<style scoped lang="scss">
.health,
.checks {
  display: grid;
  gap: var(--section-gap);
  grid-template-columns: minmax(0, 1fr);
}
.toolbar,
.heading,
.badge {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
h1,
h2 {
  margin-right: auto;
}
time {
  color: var(--text-secondary);
  font-size: 12px;
}
.checks {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}
.heading .el-icon {
  box-sizing: content-box;
  background: var(--color-primary-soft);
  color: var(--color-action);
  padding: 8px;
  border-radius: var(--radius-control);
}
p {
  margin-top: 16px;
  color: var(--text-secondary);
}
.badge {
  font-size: 12px;
  font-weight: 500;
  gap: 8px;
  border: 1px solid;
  border-radius: var(--radius-badge);
  padding: 2px 8px;
}
.badge::before {
  content: '';
  width: 6px;
  height: 6px;
  border-radius: 50%;
}
@each $tone in success, warning, danger, neutral {
  .#{$tone} {
    color: var(--status-#{$tone}-text);
    background: var(--status-#{$tone}-bg);
    border-color: var(--status-#{$tone}-border);
  }
  .#{$tone}::before {
    background: var(--status-#{$tone}-dot);
  }
}
.requests {
  padding: 0;
}
.requests h2 {
  padding: var(--card-padding);
}
.scroll {
  overflow-x: auto;
  border-radius: 0 0 var(--radius-panel) var(--radius-panel);
}
table {
  border-collapse: collapse;
  width: 100%;
  text-align: left;
  white-space: nowrap;
}
th,
td {
  padding: 8px var(--card-padding);
}
th {
  background: var(--bg-subtle);
  height: var(--table-header-height);
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 500;
}
td {
  border-top: 1px solid var(--border-subtle);
  height: var(--table-row-height);
}
tbody tr:hover {
  background: var(--bg-row-hover);
}
.number {
  text-align: right;
}
b {
  color: var(--color-action);
  margin-right: 4px;
}
@media (max-width: 767px) {
  .checks {
    grid-template-columns: 1fr;
  }
  time {
    order: 1;
    width: 100%;
  }
}
</style>
