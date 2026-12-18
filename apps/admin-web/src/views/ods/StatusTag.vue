<script setup lang="ts">
import { states } from './read'
defineProps<{ status: number }>()
</script>
<template>
  <span
    class="ods-tag"
    :data-tone="['neutral', 'info', 'success', 'warning', 'danger', 'neutral', 'neutral'][status]"
    >{{ states[status] ?? '未知' }}</span
  >
</template>
