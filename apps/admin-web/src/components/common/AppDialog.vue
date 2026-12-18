<script setup lang="ts">
import { ElDialog } from 'element-plus'
import 'element-plus/es/components/dialog/style/css'
const visible = defineModel<boolean>({ required: true })
defineProps<{ title: string; width?: number; locked?: boolean; success?: boolean }>()
defineEmits<{ closed: [] }>()
</script>
<template>
  <ElDialog
    v-model="visible"
    :title="title"
    :width="width ?? 460"
    align-center
    append-to-body
    class="app-dialog"
    :class="{ 'is-success': success }"
    modal-class="app-backdrop"
    transition="app-fade"
    :close-on-click-modal="false"
    :close-on-press-escape="!locked"
    :show-close="!locked"
    @closed="$emit('closed')"
  >
    <template #header
      ><h2>{{ title }}</h2>
      <slot name="identity"
    /></template>
    <slot />
    <template #footer><slot name="footer" /></template>
  </ElDialog>
</template>
