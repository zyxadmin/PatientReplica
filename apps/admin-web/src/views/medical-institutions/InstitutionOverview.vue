<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { ElIcon } from 'element-plus'
import { OfficeBuilding, CircleCheckFilled, WarningFilled, Lock } from '@element-plus/icons-vue'
import { getInstitutionSummary, nextCode, type InstitutionSummary } from '@/api/medicalInstitutions'
import { useAdminRead } from '@/composables/useAdminRead'

const props = defineProps<{ canCreate: boolean; autoPreview: boolean }>()
const counts = ref<InstitutionSummary>()
const code = ref('')
const { run, loading, error } = useAdminRead('未找到医疗机构服务')
const { run: readCode, loading: previewing, error: codeError } = useAdminRead('未找到编码服务')
function refreshCounts() {
  counts.value = undefined
  void run(getInstitutionSummary, (data) => {
    counts.value = data
  })
}
function refreshCode() {
  if (!props.canCreate) return
  code.value = ''
  void readCode(nextCode, (value) => {
    code.value = value
  })
}
onMounted(() => {
  refreshCounts()
  if (props.autoPreview) refreshCode()
})
defineExpose({ refreshCounts, refreshCode })

const number = new Intl.NumberFormat('zh-CN')
const percent = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 1 })
const cards = computed(() => {
  const { total = 0, enabled_count: enabled = 0, disabled_count: disabled = 0 } = counts.value ?? {}
  const ratio = total ? enabled / total : 0
  const rate = !total
    ? '—'
    : ratio > 0 && ratio < 0.001
      ? '<0.1%'
      : ratio < 1 && ratio > 0.999
        ? '>99.9%'
        : percent.format(ratio)
  return [
    { label: '机构总数', value: total, icon: OfficeBuilding, tone: 'all', hint: '全部医疗机构' },
    {
      label: '启用机构',
      value: enabled,
      icon: CircleCheckFilled,
      tone: 'enabled',
      hint: rate,
    },
    {
      label: '停用机构',
      value: disabled,
      icon: WarningFilled,
      tone: 'disabled',
      hint: '当前已停用',
    },
  ]
})
</script>

<template>
  <section
    class="overview num-tabular"
    aria-label="全局机构概览"
    :aria-busy="loading || previewing"
  >
    <article v-for="card in cards" :key="card.tone" class="panel" :class="card.tone">
      <ElIcon aria-hidden="true"><component :is="card.icon" /></ElIcon>
      <div>
        <h2>{{ card.label }}</h2>
        <strong>{{ counts ? number.format(card.value) : '—' }}</strong><span>家</span>
        <p v-if="error && card.tone === 'all'"><button @click="refreshCounts">重试统计</button></p>
        <p v-else-if="loading || error">{{ loading ? '统计中…' : '统计暂不可用' }}</p>
        <p v-else><span v-if="card.tone === 'enabled'">启用占比 </span>{{ card.hint }}</p>
      </div>
    </article>
    <article v-if="canCreate" class="panel preview">
      <ElIcon aria-hidden="true"><Lock /></ElIcon>
      <div>
        <h2>下一次编码</h2>
        <strong>{{ code || '—' }}</strong>
        <p v-if="!previewing && !code && !codeError">
          <button @click="refreshCode">预览编码</button>
        </p>
        <p v-else-if="codeError">
          <button :title="codeError" @click="refreshCode">重试获取编码</button>
        </p>
        <p v-else>{{ previewing ? '获取中…' : '以保存结果为准' }}</p>
      </div>
    </article>
  </section>
</template>

<style scoped lang="scss">
.overview {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}
article {
  --accent: var(--status-info-text);
  --wash: var(--color-primary);
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 16px var(--card-padding);
  background: linear-gradient(
    112deg,
    var(--bg-surface) 10%,
    color-mix(in srgb, var(--wash) 19%, var(--bg-surface))
  );
}
.enabled {
  --accent: var(--status-success-text);
  --wash: var(--status-success-dot);
  p {
    color: var(--accent);
  }
}
.disabled {
  --accent: var(--status-neutral-text);
  --wash: var(--status-neutral-dot);
}
.preview {
  --accent: color-mix(in oklch, var(--color-action) 60%, var(--status-danger-text));
  --wash: color-mix(in oklch, var(--color-primary) 60%, var(--status-danger-dot));
}
.el-icon {
  flex: none;
  width: 40px;
  height: 40px;
  border-radius: 10px;
  color: var(--accent);
  background: color-mix(in srgb, var(--wash) 17%, var(--bg-surface));
  font-size: 22px;
}
h2,
p {
  color: var(--text-secondary);
  font-size: 13px;
  font-weight: 500;
}
strong {
  display: inline-block;
  color: var(--text-primary);
  font-size: 26px;
  line-height: 1.25;
  margin: 2px 0;
  overflow-wrap: anywhere;
}
.preview strong {
  font-size: clamp(18px, 2cqw, 24px);
}
strong + span {
  margin-left: 4px;
  font-size: 14px;
}
p {
  font-size: 12px;
}
button {
  color: var(--color-action);
  font: inherit;
  border: 0;
  background: none;
  padding: 0;
  cursor: pointer;
  text-decoration: underline;
}
@container (min-width:741px) {
  .overview:not(:has(.preview)) {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
@container (max-width:940px) {
  article {
    gap: 8px;
    padding: 12px;
  }
  strong {
    font-size: 22px;
  }
  .el-icon {
    width: 32px;
    height: 32px;
    font-size: 18px;
  }
}
@container (max-width:740px) {
  .overview {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px;
  }
}
@container (max-width:480px) {
  article {
    padding: 6px 10px;
    position: relative;
    display: block;
  }
  .el-icon {
    position: absolute;
    top: 8px;
    right: 8px;
    width: 20px;
    height: 20px;
    font-size: 14px;
    border-radius: 6px;
  }
  .all,
  .disabled,
  .preview {
    p:not(:has(button)) {
      display: none;
    }
  }
  .enabled p {
    display: inline;
    margin-left: 4px;
  }
  .enabled p span {
    display: none;
  }
  h2 {
    padding-right: 22px;
    font-size: 12px;
  }
  strong {
    font-size: 20px;
  }
}
</style>
