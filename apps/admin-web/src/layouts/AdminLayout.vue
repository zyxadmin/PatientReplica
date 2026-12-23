<script setup lang="ts">
import NavigationGroups from './NavigationGroups.vue'
import TopbarActions from './TopbarActions.vue'
import { ElIcon } from 'element-plus'
import { Fold, Expand, Back, Right } from '@element-plus/icons-vue'
import { useAuthStore } from '@/stores/useAuthStore'
import { useLayoutStore } from '@/stores/useLayoutStore'
import { systemGroup } from '@/router/sections'

const layout = useLayoutStore()
const auth = useAuthStore()
</script>

<template>
  <div class="shell" :class="{ collapsed: layout.isCollapsed }">
    <aside>
      <RouterLink class="brand" to="/" aria-label="PatientReplica 主页">
        <svg width="32" height="32" viewBox="0 0 32 32" aria-hidden="true">
          <defs>
            <linearGradient id="brand-gradient" x2="100%" y2="45%">
              <stop stop-color="var(--nav-blue)" />
              <stop offset="1" stop-color="var(--nav-cyan)" />
            </linearGradient>
          </defs>
          <rect width="32" height="32" rx="8" fill="url(#brand-gradient)" />
          <path
            d="M5 17h6l3-9 4 16 3-10 2 3h4"
            fill="none"
            stroke="var(--el-color-white, white)"
            stroke-width="2.2"
            stroke-linecap="round"
            stroke-linejoin="round"
          />
        </svg>
        <span>PatientReplica</span>
      </RouterLink>
      <nav aria-label="主导航">
        <NavigationGroups />
      </nav>
      <button
        class="sidebar-toggle"
        type="button"
        :aria-expanded="!layout.isCollapsed"
        :aria-label="layout.isCollapsed ? '展开侧栏' : '收起侧栏'"
        @click="layout.toggleSidebar()"
      >
        <ElIcon :size="17" aria-hidden="true"
          ><Right v-if="layout.isCollapsed" /><Back v-else
        /></ElIcon>
        <span v-if="!layout.isCollapsed">收起侧栏</span>
      </button>
    </aside>
    <div class="workspace">
      <header>
        <button
          class="toggle"
          type="button"
          @click="layout.toggleSidebar()"
          aria-label="切换侧栏"
          :aria-expanded="!layout.isCollapsed"
        >
          <ElIcon :size="18"><Expand v-if="layout.isCollapsed" /><Fold v-else /></ElIcon>
        </button>
        <RouterLink class="home" to="/">管理后台</RouterLink
        ><span class="separator" aria-hidden="true">/</span><strong>{{ $route.meta.title }}</strong>
        <TopbarActions />
      </header>
      <nav v-if="auth.user" class="mobile-nav" aria-label="移动导航">
        <template v-if="auth.isAdmin">
          <RouterLink v-for="item in systemGroup.items" :key="item.path" :to="item.path">{{
            item.title
          }}</RouterLink>
        </template>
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
  --nav-blue: oklch(55% 0.2 261);
  --nav-cyan: oklch(70% 0.13 226);
  position: sticky;
  top: 0;
  z-index: 12;
  height: 100dvh;
  display: flex;
  flex-direction: column;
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
  gap: 12px;
  font-size: 19px;
  svg {
    flex: none;
    filter: drop-shadow(0 3px 5px color-mix(in srgb, var(--nav-blue) 14%, transparent));
  }
  font-weight: 700;
  letter-spacing: -0.4px;
  color: var(--text-primary);
}
a {
  text-decoration: none;
}
aside nav {
  min-height: 0;
  padding: 12px 14px;
  overflow: auto;
  scrollbar-width: thin;
}
.sidebar-toggle {
  display: flex;
  align-items: center;
  gap: 10px;
  border: 0;
  background: transparent;
  font: inherit;
  font-size: 13px;
  color: var(--text-muted);
  padding: 12px 10px;
  margin: auto 14px 12px;
  border-radius: var(--radius-control);
  cursor: pointer;
  &:hover {
    background: var(--bg-subtle);
    color: var(--color-action);
  }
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
  .sidebar-toggle {
    padding-inline: 0;
    justify-content: center;
  }
  aside nav {
    overflow: visible;
    padding-inline: 12px;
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
  .toggle,
  .sidebar-toggle {
    display: none;
  }
}
@media (max-height: 510px) {
  .collapsed aside {
    position: static;
    height: auto;
  }
}
@media (max-width: 991px) and (max-height: 510px) {
  aside {
    position: static;
    height: auto;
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
