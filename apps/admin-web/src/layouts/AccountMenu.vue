<script setup lang="ts">
import { computed, defineAsyncComponent, ref, useTemplateRef } from 'vue'
import { useRouter } from 'vue-router'
import { ElButton, ElDropdown, ElDropdownItem, ElDropdownMenu, ElIcon } from 'element-plus'
import { ArrowDown, Clock, Lock, SwitchButton, User } from '@element-plus/icons-vue'
import { getAvatar } from './avatar'
import { useAuthStore } from '@/stores/useAuthStore'
const router = useRouter()
const auth = useAuthStore()
const AccountActions = defineAsyncComponent(() => import('@/views/account/index.vue'))
const name = computed(() => auth.user?.real_name)
const expiry = computed(() =>
  auth.user ? new Date(auth.user.expires_at).toLocaleString('zh-CN', { hour12: false }) : '',
)
const action = ref<'profile' | 'password' | 'logout'>()
const avatar = ref(auth.user ? getAvatar() : undefined)
const open = ref(false)
const menu = useTemplateRef('menu')
const trigger = useTemplateRef('trigger')

function closeMenu() {
  action.value = undefined
  menu.value?.handleClose()
  trigger.value?.focus()
}
</script>

<template>
  <template v-if="!auth.user">
    <span v-if="auth.unavailable">身份查询失败</span>
    <ElButton type="primary" @click="router.push('/login')">登录</ElButton>
  </template>
  <ElDropdown
    v-else
    ref="menu"
    trigger="click"
    placement="bottom-end"
    :show-arrow="false"
    @visible-change="open = $event"
  >
    <button
      ref="trigger"
      class="account"
      type="button"
      :aria-label="name + '，用户菜单'"
      :aria-expanded="open"
      @keydown.esc="closeMenu"
    >
      <span class="avatar">
        <img
          v-if="avatar"
          :src="avatar"
          width="32"
          height="32"
          alt=""
          @error="avatar = undefined"
        />
        <ElIcon v-else :size="18"><User /></ElIcon>
      </span>
      <span class="name">{{ name }}</span>
      <ElIcon class="chevron" :size="12"><ArrowDown /></ElIcon>
    </button>
    <template #dropdown>
      <ElDropdownMenu class="account-list" @keydown.esc="closeMenu">
        <li class="profile" role="presentation">
          <strong>{{ name }}</strong><span>已登录</span>
          <p>{{ auth.user?.username }}</p>
          <p>
            <ElIcon><Clock /></ElIcon> 登录有效至 {{ expiry }}
          </p>
        </li>
        <ElDropdownItem :icon="User" @click="action = 'profile'">个人资料</ElDropdownItem>
        <ElDropdownItem :icon="Lock" @click="action = 'password'">修改密码</ElDropdownItem>
        <ElDropdownItem divided :icon="SwitchButton" @click="action = 'logout'">
          <span class="logout-label">退出登录</span>
        </ElDropdownItem>
      </ElDropdownMenu>
    </template>
  </ElDropdown>
  <AccountActions
    v-if="auth.user && action"
    :action="action"
    :avatar="avatar"
    @closed="closeMenu"
  />
</template>

<style scoped lang="scss">
.account {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 2px 8px;
  background: transparent;
  border: 0;
  border-radius: var(--radius-control);
  font: 500 14px/1.5 var(--font-ui);
  color: var(--text-primary);
  cursor: pointer;
}
.account:hover,
.account:focus-visible,
.account[aria-expanded='true'] {
  background: var(--color-primary-soft);
  color: var(--color-action);
}
.account:focus-visible {
  outline: 2px solid var(--focus-ring);
  outline-offset: 2px;
}
.avatar {
  display: grid;
  place-items: center;
  width: 32px;
  height: 32px;
  border-radius: 50%;
  overflow: hidden;
  background: var(--color-primary-soft);
  color: var(--color-action);
}
.chevron {
  color: var(--text-secondary);
}
.account[aria-expanded='true'] .chevron {
  transform: rotate(180deg);
}
.account-list {
  min-width: 176px;
  padding: 8px 0;
}
.account-list :deep(.el-dropdown-menu__item) {
  min-height: 36px;
  gap: 4px;
  color: var(--text-secondary);
}
.logout-label {
  color: var(--status-danger-text);
}
.profile {
  padding: 8px 18px 14px;
  margin-bottom: 6px;
  min-width: 222px;
  max-width: min(320px, 90vw);
  overflow-wrap: anywhere;
  border-bottom: 1px solid var(--border-default);
  color: var(--text-secondary);
  strong {
    font-size: 17px;
    color: var(--text-primary);
  }
  span {
    margin-left: 12px;
    border-radius: var(--radius-badge);
    padding: 3px 8px;
    font-size: 12px;
    background: var(--status-success-bg);
    color: var(--status-success-text);
  }
  p {
    display: flex;
    align-items: center;
    gap: 6px;
    margin-top: 6px;
  }
}
.name {
  max-width: 12em;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
@media (max-width: 767px) {
  .name {
    display: none;
  }
  .account {
    padding-inline: 4px;
    gap: 4px;
  }
}
</style>
