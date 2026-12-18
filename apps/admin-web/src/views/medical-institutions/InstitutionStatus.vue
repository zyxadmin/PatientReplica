<script setup lang="ts">
import type { InstitutionStatus } from '@/api/medicalInstitutions'
defineProps<{ status: InstitutionStatus }>()
</script>
<template>
  <span class="badge" :class="{ enabled: status === 1 }">{{ status === 1 ? '启用' : '停用' }}</span>
</template>
<style scoped lang="scss">
.badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
  font-size: 12px;
  font-weight: 500;
  padding: 2px 9px;
  border-radius: var(--radius-badge);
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
</style>
