<script setup lang="ts">
defineProps<{ success: boolean }>()
</script>
<template>
  <span class="result" :class="{ failure: !success }">{{ success ? '成功' : '失败' }}</span>
</template>
<style scoped lang="scss">
.result {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
  font-size: 12px;
  font-weight: 500;
  padding: 2px 9px;
  border-radius: var(--radius-badge);
  color: var(--status-success-text);
  background: var(--status-success-bg);
  border: 1px solid var(--status-success-border);
  &::before {
    content: '';
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--status-success-dot);
  }
  &.failure {
    color: var(--status-danger-text);
    background: var(--status-danger-bg);
    border-color: var(--status-danger-border);
    &::before {
      background: var(--status-danger-dot);
    }
  }
}
</style>
