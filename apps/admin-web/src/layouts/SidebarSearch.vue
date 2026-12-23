<script setup lang="ts">
import { nextTick, onBeforeUnmount, useTemplateRef } from 'vue'
import { ElIcon } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import { useLayoutStore } from '@/stores/useLayoutStore'

const query = defineModel<string>({ required: true })
defineEmits<{ choose: [] }>()
const layout = useLayoutStore()
const input = useTemplateRef('input')

async function shortcut(event: globalThis.KeyboardEvent) {
  if (
    event.defaultPrevented ||
    event.isComposing ||
    event.altKey ||
    event.shiftKey ||
    !(event.ctrlKey || event.metaKey) ||
    event.key.toLowerCase() !== 'k' ||
    !globalThis.matchMedia('(min-width:992px)').matches ||
    Array.from(globalThis.document.querySelectorAll('[role="dialog"][aria-modal="true"]')).some(
      (dialog) => dialog.getClientRects().length,
    )
  )
    return
  event.preventDefault()
  if (layout.isCollapsed) layout.toggleSidebar()
  await nextTick()
  input.value?.focus()
  input.value?.select()
}
globalThis.document.addEventListener('keydown', shortcut)
onBeforeUnmount(() => globalThis.document.removeEventListener('keydown', shortcut))
</script>
<template>
  <label class="menu-search">
    <ElIcon :size="16" aria-hidden="true"><Search /></ElIcon>
    <input
      ref="input"
      v-model="query"
      type="search"
      aria-label="搜索菜单"
      aria-keyshortcuts="Control+k Meta+k"
      placeholder="搜索..."
      autocomplete="off"
      @keydown.esc.stop="query = ''"
      @keydown.enter="!$event.isComposing && $emit('choose')"
    />
    <kbd v-if="!query" aria-hidden="true">Ctrl K</kbd>
  </label>
</template>
<style scoped lang="scss">
.menu-search {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 36px;
  padding: 0 10px;
  margin: 0 1px 16px;
  background: var(--bg-subtle);
  border: 1px solid var(--border-default);
  border-radius: var(--radius-control);
  box-shadow: var(--shadow-hover);
  color: var(--text-muted);
  cursor: text;
  &:focus-within {
    border-color: var(--color-primary);
    box-shadow: 0 0 0 3px var(--color-primary-soft);
  }
}
input {
  border: 0;
  outline: 0;
  background: transparent;
  color: var(--text-primary);
  font: inherit;
  flex: 1;
  min-width: 0;
  padding: 6px 0;
  &::placeholder {
    color: var(--text-muted);
  }
}
kbd {
  font: 12px var(--font-ui);
  white-space: nowrap;
}
</style>
