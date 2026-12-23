<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElButton } from 'element-plus'
import type { Membership } from '@/api/directory'
import type { AdminDetail } from '@/api/adminUsers'
import { useDirectoryOptions, display } from './useDirectoryOptions'
const props = defineProps<{
  original?: AdminDetail['memberships']
  disabled: boolean
  demoting?: boolean
}>()
const selected = defineModel<Membership[]>({ required: true })
const emit = defineEmits<{ blocked: [value: boolean] }>()
const { departments, roles, loading, error, loadOptions } = useDirectoryOptions()
const pending = ref('')
const original = computed(() => new Map(props.original?.map((x) => [x.department_id, x])))
const current = computed(() => new Map(selected.value.map((x) => [x.department_id, x.role_ids])))
const grouped = computed(() => {
  const groups = new Map<string, typeof roles.value>()
  for (const job of roles.value) {
    const list = groups.get(job.department_id) ?? []
    list.push(job)
    groups.set(job.department_id, list)
  }
  return groups
})
const missing = computed(
  () =>
    !loading.value &&
    !error.value &&
    selected.value.some(
      (m) =>
        !departments.value.some((d) => d.id === m.department_id) ||
        m.role_ids.some((id) => !grouped.value.get(m.department_id)?.some((r) => r.id === id)),
    ),
)
const blocked = computed(
  () =>
    !!pending.value ||
    missing.value ||
    ((props.demoting || selected.value.length > 0) && !!(loading.value || error.value)),
)
watch(blocked, (v) => emit('blocked', v), { immediate: true })
const effective = computed(() =>
  departments.value.flatMap((d) =>
    d.status
      ? (grouped.value.get(d.id) ?? [])
          .filter((r) => r.status && current.value.get(d.id)?.includes(r.id))
          .map((r) => d.name + ' / ' + r.name)
      : [],
  ),
)
function remove(id: string) {
  selected.value = selected.value.filter((x) => x.department_id !== id)
  pending.value = ''
}
function toggle(id: string, event: globalThis.Event) {
  if (props.disabled || pending.value) return
  if (!current.value.has(id))
    selected.value = [...selected.value, { department_id: id, role_ids: [] }]
  else if (!current.value.get(id)?.length) remove(id)
  else {
    if (event.target instanceof globalThis.HTMLInputElement) event.target.checked = true
    pending.value = id
  }
}
function toggleRole(department: string, id: string) {
  if (props.disabled || pending.value) return
  selected.value = selected.value.map((item) =>
    item.department_id !== department
      ? item
      : {
          ...item,
          role_ids: item.role_ids.includes(id)
            ? item.role_ids.filter((x) => x !== id)
            : [...item.role_ids, id],
        },
  )
}
function retained(department: string, id: string) {
  return original.value.get(department)?.roles.some((x) => x.id === id)
}
</script>
<template>
  <section class="members">
    <h3>部门与角色</h3>
    <p v-if="loading" role="status">正在加载部门和角色…</p>
    <p v-else-if="error" role="alert">{{ error }} <ElButton @click="loadOptions">重试</ElButton></p>
    <p v-else-if="missing" role="alert">原归属已变化，请关闭后重新查看账号。</p>
    <p v-else-if="!departments.length">暂无部门，可不分配。</p>
    <template v-else>
      <p>可选择多个部门，也可只选部门。停用关系可保留或移除。</p>
      <div class="choices">
        <div v-for="group in departments" :key="group.id" class="unit">
          <label
            ><input
              type="checkbox"
              :checked="current.has(group.id)"
              :disabled="disabled || !!pending || (!group.status && !original.has(group.id))"
              @change="toggle(group.id, $event)"
            />{{ display(group) }}</label
          >
          <div v-if="pending === group.id" role="alert">
            移除后将失去的角色为{{
              grouped
                .get(group.id)
                ?.filter((r) => current.get(group.id)?.includes(r.id))
                .map(display)
                .join('、')
            }}。
            <div>
              <ElButton @click="pending = ''">保留部门</ElButton
              ><ElButton @click="remove(group.id)">确认移除</ElButton>
            </div>
          </div>
          <div v-if="current.has(group.id)" class="jobs">
            <label v-for="job in grouped.get(group.id)" :key="job.id">
              <input
                type="checkbox"
                :checked="current.get(group.id)?.includes(job.id)"
                :disabled="
                  disabled ||
                  !!pending ||
                  ((!group.status || !job.status) && !retained(group.id, job.id))
                "
                @change="toggleRole(group.id, job.id)"
              />{{ display(job) }}</label
            >
            <span v-if="!grouped.has(group.id)">暂无角色</span>
          </div>
        </div>
      </div>
    </template>
    <section v-if="demoting" aria-label="降权预览" class="preview">
      <strong>降权后生效的角色</strong>
      <p>
        {{
          loading || error || missing
            ? '请先核对部门与角色'
            : effective.join('、') || '无有效角色，账号将没有业务权限。'
        }}
      </p>
    </section>
  </section>
</template>
<style scoped lang="scss">
.members {
  min-width: 0;
  line-height: 1.6;
}
h3 {
  font-size: 14px;
  color: var(--text-primary);
}
p,
.jobs {
  color: var(--text-secondary);
  font-size: 13px;
}
.choices,
.preview {
  margin-top: 8px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-control);
  overflow: auto;
  max-height: 240px;
}
.unit,
.preview {
  padding: 10px 12px;
}
.unit + .unit {
  border-top: 1px solid var(--border-default);
}
.jobs {
  display: flex;
  gap: 10px 16px;
  flex-wrap: wrap;
  margin: 8px 0 0 24px;
}
label {
  display: flex;
  align-items: center;
  gap: 8px;
  overflow-wrap: anywhere;
  cursor: pointer;
}
input {
  margin: 0;
  flex: none;
  accent-color: var(--color-primary);
  width: 16px;
  height: 16px;
}
label:has(:disabled) {
  cursor: not-allowed;
  color: var(--text-muted);
}
.preview {
  background: var(--bg-row-hover);
}
[role='alert'] {
  margin-block: 8px;
  color: var(--status-danger-text);
}
</style>
