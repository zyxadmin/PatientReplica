<script setup lang="ts">
import { computed } from 'vue'
import { ElIcon, ElTooltip } from 'element-plus'
import { Bell, Moon, Help, Sunny } from '@element-plus/icons-vue'
import { useLayoutStore } from '@/stores/useLayoutStore'
import AccountMenu from './AccountMenu.vue'

const layout = useLayoutStore()
const themeLabel = computed(() => (layout.isDark ? '切换到亮色主题' : '切换到暗色主题'))
const notificationLabel = computed(() => (layout.hasUnread ? '通知，有未读消息' : '通知'))
</script>

<template>
  <div class="actions" role="group" aria-label="全局操作">
    <ElTooltip :content="themeLabel" placement="bottom" effect="light">
      <button type="button" :aria-label="themeLabel" @click="layout.toggleTheme()">
        <ElIcon :size="20"><Sunny v-if="layout.isDark" /><Moon v-else /></ElIcon>
      </button>
    </ElTooltip>
    <ElTooltip :content="notificationLabel" placement="bottom" effect="light">
      <button type="button" :aria-label="notificationLabel" aria-disabled="true">
        <ElIcon :size="20"><Bell /></ElIcon>
        <span v-if="layout.hasUnread" class="unread" aria-hidden="true"></span>
      </button>
    </ElTooltip>
    <ElTooltip content="帮助" placement="bottom" effect="light">
      <button type="button" aria-label="帮助" aria-disabled="true">
        <ElIcon :size="20"><Help /></ElIcon>
      </button>
    </ElTooltip>
    <span class="divider" aria-hidden="true"></span>
    <AccountMenu />
  </div>
</template>

<style scoped lang="scss">
.actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-left: auto;
}
button {
  position: relative;
  display: grid;
  place-items: center;
  width: 36px;
  height: 36px;
  padding: 0;
  border: 0;
  color: var(--text-secondary);
  background: transparent;
  border-radius: var(--radius-control);
  cursor: pointer;
}
button[aria-disabled='true'] {
  cursor: default;
}
button:hover,
button:focus-visible {
  color: var(--color-action);
  background: var(--color-primary-soft);
}
.actions button:focus-visible {
  outline: 2px solid var(--focus-ring);
}
.unread {
  position: absolute;
  top: 6px;
  right: 7px;
  width: 8px;
  height: 8px;
  border: 1px solid var(--bg-surface);
  background: var(--status-danger-dot);
  border-radius: 50%;
}
.divider {
  height: 20px;
  border-left: 1px solid var(--border-default);
}
</style>
