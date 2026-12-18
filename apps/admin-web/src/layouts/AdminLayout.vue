<script setup lang="ts">
import NavigationGroups from './NavigationGroups.vue'
import TopbarActions from './TopbarActions.vue'
import { ElIcon } from 'element-plus'
import { Monitor, Fold, Expand, User, Document } from '@element-plus/icons-vue'
import { useAuthStore } from '@/stores/useAuthStore'
import { useLayoutStore } from '@/stores/useLayoutStore'

const layout = useLayoutStore()
const auth = useAuthStore()
</script>

<template>
  <div class="shell" :class="{ collapsed: layout.isCollapsed }">
    <aside>
      <RouterLink class="brand" to="/" aria-label="PatientReplica 主页">
        <svg width="32" height="32" viewBox="0 0 32 32" aria-hidden="true">
          <rect width="32" height="32" rx="9" fill="var(--color-primary)" />
          <path
            d="M5 17h6l3-9 4 16 3-10 2 3h4"
            fill="none"
            stroke="var(--text-on-action)"
            stroke-width="2.2"
            stroke-linecap="round"
            stroke-linejoin="round"
          />
        </svg>
        <span>PatientReplica</span>
      </RouterLink>
      <nav aria-label="主导航">
        <RouterLink v-if="auth.user" :to="{ name: 'operation-logs' }" aria-label="操作日志"
          ><ElIcon :size="18"><Document /></ElIcon><span>操作日志</span></RouterLink
        >
        <RouterLink v-if="auth.user" :to="{ name: 'admin-users' }" aria-label="管理员管理"
          ><ElIcon :size="18"><User /></ElIcon><span>管理员管理</span></RouterLink
        >
        <NavigationGroups v-if="auth.user" />
        <RouterLink :to="{ name: 'health' }" aria-label="系统状态"
          ><ElIcon :size="18"><Monitor /></ElIcon><span>系统状态</span></RouterLink
        >
      </nav>
    </aside>
    <div class="workspace">
      <header>
        <button
          class="toggle"
          type="button"
          @click="layout.toggleSidebar()"
          :aria-label="layout.isCollapsed ? '展开侧栏' : '收起侧栏'"
          :aria-expanded="!layout.isCollapsed"
        >
          <ElIcon :size="18"><Expand v-if="layout.isCollapsed" /><Fold v-else /></ElIcon>
        </button>
        <RouterLink class="home" to="/">管理后台</RouterLink
        ><span class="separator" aria-hidden="true">/</span><strong>{{ $route.meta.title }}</strong>
        <TopbarActions />
      </header>
      <nav v-if="auth.user" class="mobile-nav" aria-label="移动导航">
        <RouterLink to="/operation-logs">操作日志</RouterLink>
        <RouterLink to="/admin-users">管理员管理</RouterLink>
        <NavigationGroups mobile />
        <RouterLink to="/health">系统状态</RouterLink>
      </nav>
      <main><slot /></main>
    </div>
  </div>
</template>

<style scoped lang="scss">
.shell {
  display: grid;
  grid-template-columns: var(--sidebar-width) minmax(0, 1fr);
  min-height: 100dvh;
}
aside,
header {
  background: var(--bg-surface);
}
aside {
  border-right: 1px solid var(--border-default);
}
.brand,
nav a,
header,
.toggle {
  display: flex;
  align-items: center;
  gap: 12px;
}
.brand {
  min-height: var(--topbar-height);
  padding: 0 20px;
  font-size: 18px;
  font-weight: 700;
  letter-spacing: -0.4px;
  color: var(--text-primary);
}
a {
  text-decoration: none;
}
nav {
  padding: 20px 12px;
}
nav a {
  padding: 12px 16px;
  position: relative;
  color: var(--text-secondary);
  border-radius: var(--radius-control);
}
nav a:hover,
.toggle:hover {
  background: var(--bg-subtle);
}
nav .router-link-active {
  background: var(--color-primary-soft);
  color: var(--color-action);
  font-weight: 600;
}
.router-link-active::before {
  content: '';
  background: var(--color-primary);
  width: 3px;
  height: 20px;
  position: absolute;
  left: 0;
  border-radius: var(--radius-control);
}
header {
  min-height: var(--topbar-height);
  padding: 8px var(--page-padding);
  border-bottom: 1px solid var(--border-default);
  color: var(--text-muted);
  flex-wrap: wrap;
}
header a {
  color: var(--text-secondary);
}
header a:hover {
  text-decoration: underline;
}
strong {
  font-weight: 500;
  color: var(--text-primary);
}
.toggle {
  border: 0;
  color: var(--text-secondary);
  background: transparent;
  border-radius: var(--radius-control);
  padding: 8px;
  margin-left: -8px;
  cursor: pointer;
}

.mobile-nav {
  display: none;
}
main {
  padding: var(--page-padding);
}
@mixin compact {
  grid-template-columns: 68px minmax(0, 1fr);
  .brand,
  aside nav a {
    padding-inline: 0;
    justify-content: center;
  }
  aside span {
    display: none;
  }
}
.collapsed {
  @include compact;
}
@media (max-width: 991px) {
  .shell {
    @include compact;
  }
  .toggle {
    display: none;
  }
}
@media (max-width: 767px) {
  .shell {
    display: block;
  }
  aside {
    display: none;
  }
  .mobile-nav {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 4px;
    padding: 6px var(--page-padding);
    background: var(--bg-surface);
    border-bottom: 1px solid var(--border-default);
    a {
      padding: 8px 0;
      justify-content: center;
    }
  }
  header {
    gap: 8px;
  }
}

@media (max-width: 400px) {
  .home,
  .separator {
    display: none;
  }
}
</style>
