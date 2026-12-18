<script setup lang="ts">
import { ElButton } from 'element-plus'
defineProps<{ loading: boolean; error: string; empty?: string; retryLabel?: string }>()
defineEmits<{ retry: [] }>()
</script>
<template>
  <div v-if="loading" class="feedback" role="status">正在加载…</div>
  <div v-else-if="error" class="feedback danger" role="alert">
    {{ error }}<ElButton @click="$emit('retry')">{{ retryLabel || '重试' }}</ElButton>
  </div>
  <div v-else-if="empty" class="feedback" role="status">{{ empty }}</div>
  <slot v-else />
</template>
