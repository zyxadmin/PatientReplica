<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { ElButton, ElIcon } from 'element-plus'
import { Check, Remove } from '@element-plus/icons-vue'
import PermissionBranch from './PermissionBranch.vue'
import { getTree, type PermissionMenu } from '@/api/directory'
import { useAdminRead } from '@/composables/useAdminRead'
const selected = defineModel<string[]>({ required: true })
const emit = defineEmits<{ ready: [value: boolean] }>()
const menus = ref<PermissionMenu[]>([])
const leaves = computed(() =>
  menus.value.flatMap((menu) => menu.children.flatMap((group) => group.children)),
)
const byCode = computed(() => new Map(leaves.value.map((leaf) => [leaf.code, leaf])))
const selectedCodes = computed(() => new Set(selected.value))
const { run, error, loading } = useAdminRead()
const invalid = ref(false)
const pending = ref<string[]>([])
const confirmation = ref<globalThis.HTMLElement>()
function load() {
  invalid.value = false
  emit('ready', false)
  void run(getTree, (data) => {
    menus.value = data
    invalid.value = selected.value.some(
      (code) => !byCode.value.get(code)?.requires.every((dep) => selectedCodes.value.has(dep)),
    )
    emit('ready', !invalid.value)
  })
}
onMounted(load)
function toggle(codes: string[], add: boolean) {
  if (pending.value.length) return
  const next = new Set(selected.value)
  if (add) {
    const include = (code: string) => {
      if (next.has(code)) return
      next.add(code)
      byCode.value.get(code)?.requires.forEach(include)
    }
    codes.forEach(include)
    selected.value = [...next]
    return
  }
  codes.forEach((code) => next.delete(code))
  let before
  do {
    before = next.size
    for (const leaf of leaves.value)
      if (leaf.requires.some((code) => !next.has(code))) next.delete(leaf.code)
  } while (next.size !== before)
  const removed = selected.value.filter((code) => !next.has(code))
  if (removed.some((code) => !codes.includes(code))) {
    pending.value = removed
    emit('ready', false)
    void nextTick(() => confirmation.value?.focus())
  } else selected.value = [...next]
}
function confirmRemove(remove: boolean) {
  if (remove) selected.value = selected.value.filter((x) => !pending.value.includes(x))
  pending.value = []
  emit('ready', true)
}
</script>
<template>
  <p v-if="loading" role="status">正在加载权限…</p>
  <p v-else-if="error || invalid" role="alert">
    {{ error || '角色权限与目录不一致，请重新加载。' }} <ElButton @click="load">重试</ElButton>
  </p>
  <template v-else>
    <div class="panel summary">
      已选 {{ selected.length }} / {{ leaves.length }} 项
      <ElButton
        class="danger"
        :icon="Remove"
        :disabled="!!pending.length || !selected.length"
        @click="selected = []"
        >全部撤销</ElButton
      >
    </div>
    <p v-if="!selected.length">保存后该角色将没有业务权限。</p>
    <PermissionBranch
      v-for="menu in menus"
      :key="menu.key"
      menu
      :name="menu.name"
      :codes="menu.children.flatMap((group) => group.children.map((item) => item.code))"
      :selected="selectedCodes"
      :locked="!!pending.length"
      @toggle="toggle"
    >
      <PermissionBranch
        v-for="group in menu.children"
        :key="group.key"
        :name="group.name"
        :codes="group.children.map((item) => item.code)"
        :selected="selectedCodes"
        :locked="!!pending.length"
        @toggle="toggle"
      >
        <div class="operations">
          <div v-for="item in group.children" :key="item.code">
            <label class="chip" :class="{ checked: selectedCodes.has(item.code) }">
              <input
                type="checkbox"
                :key="pending.length"
                :disabled="!!pending.length"
                :checked="selectedCodes.has(item.code)"
                @change="toggle([item.code], !selectedCodes.has(item.code))"
              />
              <ElIcon v-if="selectedCodes.has(item.code)"><Check /></ElIcon>{{ item.name }}
            </label>
            <small v-if="item.requires.length"
              >需要{{ item.requires.map((code) => byCode.get(code)?.name).join('、') }}</small
            >
          </div>
        </div>
      </PermissionBranch>
    </PermissionBranch>
    <div v-if="pending.length" ref="confirmation" tabindex="-1" role="alert">
      <p>将同时取消{{ pending.map((code) => byCode.get(code)?.name).join('、') }}。</p>
      <ElButton @click="confirmRemove(false)">保留权限</ElButton>
      <ElButton @click="confirmRemove(true)">确认取消</ElButton>
    </div>
  </template>
</template>
<style scoped lang="scss">
.summary,
.operations {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}
.summary {
  justify-content: space-between;
  padding-block: 12px;
}
.operations {
  align-items: flex-start;
  margin: 4px 0 8px 38px;
}
.operations > div {
  max-width: 100%;
}
label {
  cursor: pointer;
  position: relative;
}
label:has(input:focus-visible) {
  outline: 2px solid var(--directory-focus);
  outline-offset: 2px;
}
label:has(input:disabled) {
  cursor: not-allowed;
  opacity: 0.65;
}
label:hover {
  border-color: var(--color-primary);
}
input {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  margin: 0;
  cursor: inherit;
  opacity: 0;
}
small {
  display: block;
  margin-top: 4px;
  text-align: center;
  color: var(--text-secondary);
}
[role='alert'] {
  padding: 12px;
  background: var(--bg-surface);
  border-radius: var(--radius-panel);
}
[role='alert'] p {
  margin-bottom: 8px;
}
[role='alert'] .el-button + .el-button {
  margin-left: 8px;
}
@media (max-width: 480px) {
  .operations {
    margin-left: 0;
  }
}
</style>
