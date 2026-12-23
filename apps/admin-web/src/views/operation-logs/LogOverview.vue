<script setup lang="ts">
import { computed } from 'vue'
import type { LogSummary } from '@/api/operationLogs'
import { formatTime } from '@/utils/localTime'

const props = defineProps<{
  summary?: LogSummary
  moduleColors: ReadonlyMap<string, string>
  operatorColors: ReadonlyMap<string, string>
  requestedAt?: string
  loading: boolean
  failed: boolean
}>()
defineEmits<{ refresh: [] }>()
const number = new Intl.NumberFormat('zh-CN')
const percent = new Intl.NumberFormat('zh-CN', {
  style: 'percent',
  minimumFractionDigits: 1,
  maximumFractionDigits: 2,
})
const total = computed(() => props.summary?.total ?? 0)
const ratio = computed(() =>
  total.value && props.summary ? props.summary.success_count / total.value : 0,
)
const rate = computed(() => {
  if (!total.value) return '—'
  if (props.summary?.failure_count && ratio.value >= 0.99995) return '>99.99%'
  if (props.summary?.success_count && ratio.value < 0.00005) return '<0.01%'
  return percent.format(ratio.value)
})
const localTime = computed(() => (props.requestedAt ? formatTime(props.requestedAt) : ''))
</script>
<template>
  <section class="cards num-tabular" aria-label="全局操作统计" :aria-busy="loading">
    <article class="panel overview">
      <header>
        <h2>
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <circle cx="12" cy="12" r="9" />
            <path d="M12 6.8V12l3.4 2.3" />
          </svg>
          操作日志总览
        </h2>
        <span class="badge" :class="{ failed, pending: loading || !summary }" role="status">{{
          loading ? '更新中' : failed ? '更新失败' : summary ? '统计已更新' : '暂无记录'
        }}</span>
      </header>
      <strong>{{ number.format(total) }}</strong>
      <p>累计审计记录</p>
      <footer>
        <span>当前快照 {{ summary?.snapshot_id ? '#' + summary.snapshot_id : '—' }}</span>
        <button
          type="button"
          aria-label="刷新统计"
          title="刷新统计"
          :disabled="loading"
          @click="$emit('refresh')"
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M20 4v5h-5M4 20v-5h5M20 9a8.4 8.4 0 0 0-15.8.5M4 15a8.4 8.4 0 0 0 15.8-.5" />
          </svg>
        </button>
      </footer>
    </article>
    <article class="panel">
      <h2>
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M3 3v17h18M6 14l4.5-4.5L14 13l6-6" />
        </svg>
        操作结果统计
      </h2>
      <dl>
        <div>
          <dt>成功</dt>
          <dd>{{ number.format(summary?.success_count ?? 0) }}</dd>
        </div>
        <div>
          <dt>失败</dt>
          <dd :class="{ failure: summary?.failure_count }">
            {{ number.format(summary?.failure_count ?? 0) }}
          </dd>
        </div>
      </dl>
      <div class="bar" :class="{ failures: summary?.failure_count }" aria-hidden="true">
        <span :style="{ width: ratio * 100 + '%' }" />
      </div>
      <p class="rate">成功率 {{ rate }}</p>
    </article>
    <article class="panel">
      <h2>
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <rect x="3" y="3" width="7" height="7" rx="2" />
          <rect x="14" y="3" width="7" height="7" rx="2" />
          <rect x="3" y="14" width="7" height="7" rx="2" />
          <rect x="14" y="14" width="7" height="7" rx="2" />
        </svg>
        高频操作模块
      </h2>
      <ol v-if="summary?.top_modules.length" class="modules" tabindex="0" aria-label="高频操作模块">
        <li
          v-for="item in summary.top_modules"
          :key="item.module"
          :style="{ backgroundColor: moduleColors.get(item.module) }"
        >
          {{ item.module_name }} · {{ number.format(item.count) }}次
        </li>
      </ol>
      <p v-else class="empty">暂无模块记录</p>
    </article>
    <article class="panel">
      <header>
        <h2>
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <circle cx="9" cy="7.5" r="3.7" />
            <path
              d="M2.5 20v-1.4a4.3 4.3 0 0 1 4.3-4.3h4.4a4.3 4.3 0 0 1 4.3 4.3V20M16 4a3.7 3.7 0 0 1 0 7.1m2 3.4a4.4 4.4 0 0 1 3.5 4.3V20"
            />
          </svg>
          最近活跃操作人
        </h2>
        <span v-if="requestedAt" class="latest" role="status"
          >最新
          <time :datetime="requestedAt" :title="'统计请求时间（本地）' + localTime">{{
            localTime.slice(-8)
          }}</time></span
        >
      </header>
      <ol
        v-if="summary?.recent_operators.length"
        class="people"
        tabindex="0"
        aria-label="最近活跃操作人"
      >
        <li
          v-for="person in summary.recent_operators"
          :key="person.operator_id"
          :style="{ backgroundColor: operatorColors.get(person.operator_id) }"
        >
          <span aria-hidden="true" class="avatar">{{
            Array.from(person.operator_name.trim())[0]
          }}</span>
          <span>{{ person.operator_name }}</span>
        </li>
      </ol>
      <p v-else class="empty">暂无操作人</p>
    </article>
  </section>
</template>
<style scoped lang="scss">
.cards {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--section-gap);
  color: var(--text-secondary);
  font-size: 12px;
  overflow-wrap: anywhere;
}
article {
  display: flex;
  flex-direction: column;
  min-height: 162px;
  padding: 16px 17px;
  --accent: var(--status-success-dot);
  background: linear-gradient(
    135deg,
    var(--bg-surface),
    color-mix(in srgb, var(--accent) 12%, var(--bg-surface))
  );
  &:nth-child(3) {
    --accent: var(--status-warning-dot);
  }
  &:nth-child(4) {
    --accent: var(--status-info-dot);
  }
}
header,
h2,
footer,
button,
li {
  display: flex;
  align-items: center;
  gap: 6px;
}
header,
footer {
  justify-content: space-between;
  flex-wrap: wrap;
}
h2 {
  font-size: 14px;
  line-height: 20px;
}
svg {
  flex: none;
  width: 16px;
  height: 16px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.8;
  stroke-linejoin: round;
  stroke-linecap: round;
}
h2 svg {
  color: var(--accent);
}
.overview {
  --tint: color-mix(in srgb, var(--color-primary) 9%, var(--bg-surface));
  background: linear-gradient(135deg, var(--bg-row-hover), var(--tint));
  border-color: color-mix(in srgb, var(--color-primary) 20%, var(--border-default));
  padding-bottom: 8px;
  h2 svg {
    color: var(--color-action);
  }
}
.badge,
.latest {
  font-size: 11px;
  border-radius: var(--radius-badge);
  white-space: nowrap;
  padding: 2px 7px;
  line-height: 16px;
  font-weight: 500;
}
.badge {
  background: color-mix(in srgb, var(--status-success-dot) 11%, var(--status-success-bg));
  color: var(--status-success-text);
}
.latest,
.pending {
  background: var(--bg-canvas);
  color: var(--text-secondary);
}
.failed {
  background: var(--status-danger-bg);
  color: var(--status-danger-text);
}
strong {
  color: color-mix(in srgb, var(--color-action) 25%, var(--text-primary));
  font-size: 30px;
  line-height: 36px;
  letter-spacing: -0.02em;
  margin: 12px 0 2px;
}
footer {
  flex-wrap: nowrap;
  gap: 4px;
  margin-top: auto;
  padding-top: 5px;
  border-top: 1px solid color-mix(in srgb, var(--text-secondary) 12%, transparent);
  font-size: 11px;
}
button {
  border: none;
  background: transparent;
  color: inherit;
  cursor: pointer;
  justify-content: center;
  width: 30px;
  height: 30px;
  margin-right: -6px;
  border-radius: var(--radius-control);
  flex: none;
  &:hover {
    background: var(--bg-surface);
    color: var(--color-action);
  }
  &:disabled {
    cursor: wait;
  }
}
@media (prefers-reduced-motion: no-preference) {
  button:disabled svg {
    animation: spin 1s linear infinite;
  }
}
@keyframes spin {
  to {
    transform: rotate(1turn);
  }
}
dl {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
  margin: 14px 0;
  div {
    min-width: 35%;
    max-width: 100%;
  }
}
dd {
  margin: 1px 0 0;
  font-size: 26px;
  font-weight: 700;
  line-height: 1.2;
  letter-spacing: -0.02em;
  color: var(--text-muted);
}
dl div:first-child dd {
  color: var(--status-success-dot);
}
.failure {
  color: var(--status-danger-text);
}
.bar {
  margin-top: auto;
  height: 7px;
  background: var(--border-default);
  border-radius: var(--radius-badge);
  overflow: hidden;
  &.failures {
    background: var(--status-danger-dot);
  }
  span {
    display: block;
    height: 100%;
    background: var(--status-success-dot);
    border-radius: inherit;
  }
}
.rate {
  margin-top: 5px;
  font-size: 11px;
}
ol,
.empty {
  margin: 14px 0 0;
  padding: 0;
}
ol {
  list-style: none;
  display: grid;
  gap: 6px;
  max-height: 108px;
  overflow-y: auto;
  padding-right: 4px;
  scrollbar-width: thin;
}
li {
  min-width: 0;
  min-height: 32px;
  border-radius: var(--radius-control);
  padding: 5px 10px;
  font-weight: 500;
  color: var(--text-primary);
}
.avatar {
  display: grid;
  place-items: center;
  flex: none;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  font-size: 10px;
  color: var(--bg-surface);
  background: var(--text-muted);
}
@container (max-width:1080px) {
  article {
    padding-inline: 14px;
  }
  h2 {
    font-size: 13px;
    gap: 5px;
  }
}
@container (max-width:490px) {
  .cards {
    grid-template-columns: minmax(0, 1fr);
  }
  article {
    min-height: 0;
    padding-inline: 16px;
  }
  .overview p {
    margin-bottom: 12px;
  }
}
</style>
