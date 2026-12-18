<script setup lang="ts">
import { computed } from 'vue'
const props = defineProps<{ length: number; types: number }>()
const level = computed(() =>
  !props.length
    ? 0
    : props.length < 8 || props.types < 2
      ? 1
      : props.types < 3
        ? 2
        : props.types === 4 && props.length >= 12
          ? 4
          : 3,
)
</script>
<template>
  <div class="strength" :data-level="level">
    <span v-for="n in 4" :key="n" :class="{ active: n <= level }" />
    <small aria-live="polite">密码强度：{{ ['未输入', '弱', '中', '强', '很强'][level] }}</small>
  </div>
</template>
<style scoped lang="scss">
.strength {
  display: flex;
  gap: 6px;
  align-items: center;
  margin-top: 8px;
  color: var(--modal-muted);
  --tone: var(--status-success-dot);
  &[data-level='1'] {
    --tone: var(--status-danger-dot);
  }
  &[data-level='2'] {
    --tone: var(--status-warning-dot);
  }
  span {
    flex: 1;
    height: 4px;
    border-radius: 999px;
    background: var(--modal-line);
    transition: background 0.15s;
  }
  .active {
    background: var(--tone);
  }
  small {
    font-size: 12px;
  }
  &:not([data-level='0']) small {
    color: var(--tone);
  }
}
</style>
