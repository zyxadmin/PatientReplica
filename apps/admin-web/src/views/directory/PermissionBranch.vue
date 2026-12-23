<script setup lang="ts">
import { computed, ref, useId } from 'vue'
import { ArrowRight, Folder, Coin } from '@element-plus/icons-vue'
import { ElIcon, ElTooltip } from 'element-plus'

const props = defineProps<{
  name: string
  codes: string[]
  selected: ReadonlySet<string>
  locked: boolean
  menu?: boolean
}>()
const emit = defineEmits<{ toggle: [codes: string[], add: boolean] }>()
const expanded = ref(true)
const region = useId()
const count = computed(() => props.codes.filter((code) => props.selected.has(code)).length)
const full = computed(() => count.value === props.codes.length)
</script>
<template>
  <section :class="menu ? 'menu' : 'module'">
    <div class="branch">
      <!-- 让 Enter 和空格激活折叠按钮，避免被提示层拦截。 -->
      <ElTooltip :content="(expanded ? '折叠' : '展开') + name" :trigger-keys="[]"
        ><span class="toggle"
          ><button
            type="button"
            :aria-controls="region"
            :aria-expanded="expanded"
            :aria-label="(expanded ? '折叠' : '展开') + name"
            @click="expanded = !expanded"
          >
            <ElIcon><ArrowRight /></ElIcon></button></span
      ></ElTooltip>
      <label>
        <input
          type="checkbox"
          :key="Number(locked)"
          :disabled="locked"
          :checked="full"
          :indeterminate="count > 0 && !full"
          @change="emit('toggle', codes, !full)"
        />
        <ElIcon class="badge"><component :is="menu ? Coin : Folder" /></ElIcon>{{ name }}
      </label>
      <span class="num-tabular">{{ count }} / {{ codes.length }}</span>
    </div>
    <div :id="region" v-show="expanded"><slot /></div>
  </section>
</template>
<style scoped lang="scss">
.menu {
  border: 1px solid var(--border-default);
  background: var(--bg-surface);
  border-radius: var(--radius-panel);
  padding: 12px;
}
.branch,
label,
button {
  display: flex;
  align-items: center;
}
.branch {
  min-height: 44px;
  padding: 0 14px 0 4px;
  gap: 4px;
  font-weight: 600;
  color: var(--text-primary);
}
.menu > .branch {
  color: var(--color-action);
  background: var(--color-primary-soft);
  border-radius: var(--radius-control);
}
.module {
  background: var(--bg-row-hover);
  margin-top: 12px;
  border-radius: var(--radius-control);
  padding: 4px 8px 8px;
}
.badge {
  width: 26px;
  height: 26px;
  color: var(--color-action);
  background: var(--color-primary-soft);
  border-radius: var(--radius-control);
}
label {
  gap: 8px;
  min-height: 32px;
  cursor: pointer;
}
input {
  flex: none;
  width: 16px;
  height: 16px;
  margin: 0;
  accent-color: var(--color-primary);
}
button {
  flex: none;
  justify-content: center;
  width: 32px;
  height: 32px;
  border: none;
  border-radius: var(--radius-control);
  background: transparent;
  color: inherit;
  cursor: pointer;
  &:hover {
    background: var(--bg-row-hover);
    color: var(--color-action-hover);
  }
  &[aria-expanded='true'] .el-icon {
    transform: rotate(90deg);
  }
}
.branch > .num-tabular {
  margin-left: auto;
  white-space: nowrap;
  color: var(--text-secondary);
  font-size: 13px;
  font-weight: 400;
}
@media (max-width: 420px) {
  .menu {
    padding: 8px;
  }
  .branch {
    padding: 0;
    gap: 2px;
  }
  label {
    gap: 4px;
  }
  .badge {
    width: 20px;
  }
}
</style>
