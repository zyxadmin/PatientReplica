<script setup lang="ts">
import { ElIcon } from 'element-plus'
import { InfoFilled, WarningFilled } from '@element-plus/icons-vue'
defineProps<{ warning?: boolean }>()
</script>
<template>
  <p class="callout" :class="{ warning }">
    <ElIcon :size="16"><WarningFilled v-if="warning" /><InfoFilled v-else /></ElIcon><slot />
  </p>
</template>
<style scoped lang="scss">
.callout {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 8px;
  font-size: 13px;
  line-height: 20px;
  color: var(--status-info-text);
  border: 1px solid var(--status-info-border);
  background: var(--status-info-bg);
  .el-icon {
    margin-top: 2px;
    flex: none;
  }
  &.warning {
    color: var(--status-warning-text);
    border-color: var(--status-warning-border);
    background: var(--status-warning-bg);
  }
}
</style>
