<script setup lang="ts">
import { computed, onBeforeUnmount, ref, useTemplateRef, watch } from 'vue'
import SidebarSearch from './SidebarSearch.vue'
import { useRoute } from 'vue-router'
import { ElIcon } from 'element-plus'
import { ArrowDown, Coin, Cpu, Collection, Setting, Monitor } from '@element-plus/icons-vue'
import { useAuthStore } from '@/stores/useAuthStore'
import {
  systemGroup,
  sections,
  institutionsPath,
  odsPath,
  sourcesPath,
  literaturePath,
} from '@/router/sections'
import { useLayoutStore } from '@/stores/useLayoutStore'

const props = defineProps<{ mobile?: boolean }>()
const auth = useAuthStore()
const visibleGroups = computed(() =>
  !auth.user
    ? []
    : auth.isAdmin
      ? props.mobile
        ? sections
        : [systemGroup, ...sections]
      : sections
          .map((group) => ({
            ...group,
            items: group.items.filter(
              (item) =>
                (item.path === institutionsPath && auth.canVisitInstitutions) ||
                (item.path === odsPath && auth.canViewOds) ||
                (item.path === literaturePath && auth.canSearchLiterature) ||
                (item.path === sourcesPath && auth.canViewSources),
            ),
          }))
          .filter((group) => group.items.length),
)
const query = ref('')
const keyword = computed(() => (auth.user ? query.value.trim() : ''))
const health = { title: '系统状态', path: '/health' }
const matches = computed(() => {
  const items = visibleGroups.value.flatMap((group) =>
    group.items.filter(
      (item) => group.title.includes(keyword.value) || item.title.includes(keyword.value),
    ),
  )
  if (health.title.includes(keyword.value)) items.push(health)
  return items
})
function choose() {
  if (keyword.value) root.value?.querySelector<globalThis.HTMLAnchorElement>('.matches a')?.click()
}
const icons: Record<string, typeof Cpu> = {
  [systemGroup.title]: Setting,
  数据中心: Coin,
  模型中心: Cpu,
  知识库管理: Collection,
}
const route = useRoute()
const layout = useLayoutStore()
const narrow = globalThis.matchMedia('(max-width: 991px)')
const isNarrow = ref(narrow.matches)
const flyout = computed(() => !props.mobile && (isNarrow.value || layout.isCollapsed))
const active = computed(() => (typeof route.meta.section === 'string' ? route.meta.section : ''))
const open = ref('')
const root = useTemplateRef('groups')
const prefix = props.mobile ? 'mobile-group-' : 'sidebar-group-'
let trigger: globalThis.HTMLButtonElement | undefined

function toggle(title: string, event: globalThis.MouseEvent) {
  if (event.currentTarget instanceof globalThis.HTMLButtonElement) trigger = event.currentTarget
  open.value = open.value === title ? '' : title
}
function escape() {
  if (keyword.value) {
    query.value = ''
    root.value?.querySelector('input')?.focus()
    return
  }
  if (!open.value) return
  open.value = ''
  trigger?.focus()
}
function dismiss(event: globalThis.Event) {
  if (
    flyout.value &&
    event.target instanceof globalThis.Node &&
    !root.value?.contains(event.target)
  )
    open.value = ''
}
function resized() {
  isNarrow.value = narrow.matches
}
watch(
  [() => route.path, flyout, () => auth.user?.id],
  () => {
    query.value = ''
    open.value = flyout.value || props.mobile ? '' : active.value
  },
  { immediate: true },
)
if (!props.mobile) {
  narrow.addEventListener('change', resized)
  globalThis.document.addEventListener('pointerdown', dismiss)
  globalThis.document.addEventListener('focusin', dismiss)
  onBeforeUnmount(() => {
    narrow.removeEventListener('change', resized)
    globalThis.document.removeEventListener('pointerdown', dismiss)
    globalThis.document.removeEventListener('focusin', dismiss)
  })
}
</script>
<template>
  <div ref="groups" class="groups" :class="{ flyout, mobile }" @keydown.esc="escape">
    <SidebarSearch v-if="!mobile && auth.user" v-show="!flyout" v-model="query" @choose="choose" />
    <div v-if="keyword" class="matches">
      <p v-if="!matches.length" role="status">未找到匹配的菜单</p>
      <template v-for="item in matches" :key="item.title">
        <RouterLink v-if="item.path" :to="item.path" @click="query = ''">{{
          item.title
        }}</RouterLink>
        <button v-else type="button" disabled>{{ item.title }}</button>
      </template>
    </div>
    <template v-else>
      <div v-for="(group, i) in visibleGroups" :key="group.title" class="group">
        <button
          class="parent"
          type="button"
          :class="{ active: active === group.title }"
          :title="flyout ? group.title : undefined"
          :aria-label="group.title"
          :aria-expanded="open === group.title"
          :aria-controls="prefix + i"
          @click="toggle(group.title, $event)"
        >
          <ElIcon v-if="!mobile" :size="19"><component :is="icons[group.title]" /></ElIcon>
          <template v-if="!flyout"
            >{{ group.title }}<ElIcon class="chevron" :size="12"><ArrowDown /></ElIcon
          ></template>
        </button>
        <div :id="prefix + i" v-show="open === group.title" class="children">
          <strong v-if="flyout">{{ group.title }}</strong>
          <template v-for="item in group.items" :key="item.title">
            <RouterLink
              v-if="item.path"
              :to="item.path"
              @click="(mobile || flyout) && (open = '')"
              >{{ item.title }}</RouterLink
            >
            <button v-else type="button" disabled>{{ item.title }}</button>
          </template>
        </div>
      </div>
      <RouterLink
        v-if="!mobile"
        class="parent health"
        :to="health.path"
        aria-label="系统状态"
        :title="flyout ? health.title : undefined"
      >
        <ElIcon :size="19" aria-hidden="true"><Monitor /></ElIcon
        ><span v-show="!flyout">{{ health.title }}</span>
      </RouterLink>
    </template>
  </div>
</template>
<style scoped lang="scss">
.group {
  position: relative;
}
button,
a,
strong {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  font: inherit;
  text-decoration: none;
  text-align: left;
  padding: 12px 16px;
  border: 0;
  border-radius: var(--radius-control);
  color: var(--text-secondary);
  background: transparent;
  cursor: pointer;
}
button:disabled {
  color: var(--text-muted);
  cursor: not-allowed;
}
button:hover:not(:disabled),
a:hover {
  background: var(--bg-subtle);
}
.chevron {
  margin-left: auto;
}
[aria-expanded='true'] .chevron {
  transform: rotate(180deg);
}
.active,
.parent[aria-expanded='true'] {
  color: var(--color-action);
  font-weight: 600;
}
.children {
  padding: 2px 0 6px 30px;
}
.children > * {
  padding-block: 9px;
}
.children .router-link-active,
.flyout .active,
.mobile .active {
  background: var(--color-primary-soft);
  color: var(--color-action);
  font-weight: 600;
}
.groups:not(.mobile) {
  --accent: var(--nav-blue);
  :root.dark & {
    --accent: var(--color-action);
  }
  .parent {
    font-weight: 600;
    color: var(--text-primary);
    font-size: 15px;
    min-height: 46px;
    padding-inline: 10px;
    .el-icon {
      color: var(--text-secondary);
    }
  }
  .health .el-icon::after {
    content: '';
    position: absolute;
    top: 0;
    right: -1px;
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--status-success-dot);
    box-shadow: 0 0 0 2px var(--bg-surface);
  }
  .health.router-link-active,
  .matches .router-link-active,
  .children .router-link-active {
    background: color-mix(in srgb, var(--accent) 9%, var(--bg-surface));
    color: var(--accent);
    font-weight: 600;
  }
  .matches p {
    padding: 12px 8px;
    color: var(--text-muted);
  }
}
.groups:not(.mobile):not(.flyout) {
  .children {
    margin: 0 0 8px 19px;
    padding: 0 0 0 9px;
    border-left: 2px solid color-mix(in srgb, var(--accent) 15%, var(--bg-surface));
    > * {
      position: relative;
      padding: 8px 8px 8px 27px;
      min-height: 38px;
    }
    > * + * {
      margin-top: 3px;
    }
    .router-link-active::before,
    .router-link-active::after {
      content: '';
      position: absolute;
      background: var(--accent);
    }
    .router-link-active::before {
      top: 0;
      bottom: 0;
      left: -11px;
      width: 2px;
    }
    .router-link-active::after {
      left: 11px;
      width: 6px;
      height: 6px;
      border-radius: 50%;
      box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 12%, transparent);
    }
  }
}
.groups.flyout {
  .parent {
    padding-inline: 0;
    justify-content: center;
  }
  .parent.active {
    color: var(--color-action);
  }
  .children {
    position: absolute;
    left: calc(100% + 8px);
    top: 0;
    z-index: 10;
    width: 184px;
    padding: 6px;
    background: var(--bg-surface);
    border: 1px solid var(--border-default);
    border-radius: var(--radius-panel);
    box-shadow: var(--shadow-overlay);
    strong {
      font-weight: 600;
      color: var(--text-primary);
      cursor: default;
    }
  }
}
.mobile,
.mobile .group {
  display: contents;
}
.mobile {
  .parent {
    gap: 4px;
    justify-content: center;
    padding: 8px 0;
    white-space: nowrap;
  }
  .chevron {
    margin-left: 0;
  }
  .children {
    grid-column: 1/-1;
    order: 1;
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    padding: 4px 0;
    border-top: 1px solid var(--border-default);
  }
  .children > * {
    padding-inline: 8px;
  }
}
</style>
