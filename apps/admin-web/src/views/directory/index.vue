<script setup lang="ts">
import type { Kind } from '@/api/directory'
import DirectoryList from './DirectoryList.vue'
defineProps<{ kind: Kind }>()
</script>
<template><DirectoryList :key="kind" :kind="kind" /></template>
