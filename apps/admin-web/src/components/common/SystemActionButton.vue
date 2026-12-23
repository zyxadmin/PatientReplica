<script setup lang="ts">
import { Document, EditPen, SwitchButton } from '@element-plus/icons-vue'
import { ElIcon } from 'element-plus'

const icons = {
  详情: Document,
  编辑: EditPen,
  停用: SwitchButton,
  启用: SwitchButton,
}
defineProps<{ action: keyof typeof icons }>()
</script>
<template>
  <button type="button" class="system-action" :class="{ stop: action === '停用' }">
    <ElIcon aria-hidden="true" :size="14"><component :is="icons[action]" /></ElIcon>
    {{ action }}
  </button>
</template>
<style scoped lang="scss">
.system-action {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  vertical-align: middle;
  gap: 3px;
  min-height: 30px;
  padding: 4px 7px;
  border: 1px solid var(--border-default);
  border-radius: 6px;
  background: var(--bg-surface);
  color: var(--color-action);
  font: 500 13px/20px var(--font-ui);
  white-space: nowrap;
  cursor: pointer;
  &.stop {
    color: var(--status-danger-text);
  }
  &:hover:not(:disabled) {
    border-color: color-mix(in srgb, currentColor 35%, var(--border-default));
    background: color-mix(in srgb, currentColor 6%, var(--bg-surface));
  }
  &:active:not(:disabled) {
    background: color-mix(in srgb, currentColor 12%, var(--bg-surface));
  }
  &:focus-visible {
    outline: 2px solid var(--focus-ring);
    outline-offset: 2px;
  }
  &:disabled {
    opacity: 0.55;
    cursor: not-allowed;
  }
}
</style>
