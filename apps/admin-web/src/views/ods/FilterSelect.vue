<script setup lang="ts">
import { useId } from 'vue'
import { ElOption, ElSelect } from 'element-plus'
import 'element-plus/es/components/select/style/css'

defineProps<{ label: string; all: string }>()
const model = defineModel<number | null>()
const id = useId()
</script>

<template>
  <div class="field">
    <label :for="id">{{ label }}</label>
    <ElSelect
      :id="id"
      :aria-label="label"
      :model-value="model ?? ''"
      :empty-values="[null, undefined]"
      @update:model-value="model = $event === '' ? undefined : $event"
    >
      <ElOption value="" :label="all" />
      <slot />
    </ElSelect>
  </div>
</template>
