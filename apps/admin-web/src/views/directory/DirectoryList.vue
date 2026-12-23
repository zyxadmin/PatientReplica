<script setup lang="ts">
import SystemActionButton from '@/components/common/SystemActionButton.vue'
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElButton, ElOption, ElSelect, ElIcon, ElTooltip } from 'element-plus'
import 'element-plus/es/components/select/style/css'
import 'element-plus/es/components/tooltip/style/css'
import './directory.scss'
import {
  Plus,
  ArrowLeft,
  ArrowRight,
  Filter,
  OfficeBuilding,
  User,
  Search,
  RefreshLeft,
} from '@element-plus/icons-vue'
import { listDirectory, options, type Kind, type Department } from '@/api/directory'
import { useAdminRead } from '@/composables/useAdminRead'
import { formatTime } from '@/utils/localTime'
import DirectoryDialog from './DirectoryDialog.vue'
const props = defineProps<{ kind: Kind }>()
const roles = props.kind === 'roles'
const label = roles ? '角色' : '部门'
const router = useRouter()
const departments = ref<Department[]>([])
const { run: readDepartments, error: departmentError } = useAdminRead()
function loadDepartments() {
  void readDepartments(
    (signal) => options('departments', signal),
    (data) => (departments.value = data),
  )
}
const names = computed(
  () => new Map(departments.value.map((x) => [x.id, x.name + (x.status ? '' : '（停用）')])),
)
const { loading, error, run } = useAdminRead()
const result = ref<Awaited<ReturnType<typeof listDirectory>>>()
const page = ref(1),
  status = ref(''),
  department = ref('')
const filters = ref({ status: '', department: '' })
const selected = ref<string>()
const list = ref<globalThis.HTMLElement>()
const listHeading = ref<globalThis.HTMLElement>()
let pendingRow: string | undefined
function focusOpener(id?: string) {
  const opener = list.value?.querySelector<globalThis.HTMLElement>(`[data-detail="${id}"]`)
  const target = opener ?? list.value?.querySelector<globalThis.HTMLElement>('header button')
  target?.focus()
}
async function closeDialog() {
  const id = selected.value
  selected.value = undefined
  await nextTick()
  // 慢刷新时先落在列表标题。用户已经移走焦点时不再跳回原行。
  if (id && loading.value) {
    pendingRow = id
    listHeading.value?.focus()
  } else focusOpener(id)
}
watch(
  loading,
  (busy) => {
    if (busy || !pendingRow) return
    const id = pendingRow
    pendingRow = undefined
    if (selected.value === undefined && globalThis.document.activeElement === listHeading.value)
      focusOpener(id)
  },
  { flush: 'post' },
)
function load(n: number) {
  page.value = n
  const f = filters.value
  const q = {
    page: n,
    page_size: 20,
    status: f.status === '' ? undefined : Number(f.status),
    department_id: f.department || undefined,
  }
  void run(
    (signal) => listDirectory(props.kind, q, signal),
    (data) => {
      if (n > 1 && !data.items.length && data.total <= (n - 1) * 20) {
        load(Math.max(1, Math.ceil(data.total / 20)))
        return
      }
      result.value = data
    },
  )
}
function search(reset = false) {
  if (reset) status.value = department.value = ''
  filters.value = { status: status.value, department: department.value }
  load(1)
}
onMounted(() => {
  if (roles) loadDepartments()
  load(1)
})
</script>
<template>
  <div
    ref="list"
    class="directory-list directory-ui"
    :class="{ inspecting: selected !== undefined }"
  >
    <header>
      <div>
        <h1>{{ label }}管理</h1>
        <p>
          {{
            roles
              ? '在所属部门内配置角色权限，查看关联成员。'
              : '维护部门及其状态，停用后保留已有成员和角色。'
          }}
        </p>
      </div>
      <ElButton
        :type="selected === undefined ? 'primary' : 'default'"
        :icon="Plus"
        @click="selected = ''"
        >新增{{ label }}</ElButton
      >
    </header>
    <section class="panel filters">
      <h2>
        <ElIcon><Filter /></ElIcon>筛选条件
      </h2>
      <form @submit.prevent="search()">
        <div v-if="roles">
          <label for="directory-department">所属部门</label>
          <ElSelect
            id="directory-department"
            v-model="department"
            aria-label="所属部门"
            filterable
            clearable
            placeholder="全部部门"
          >
            <ElOption v-for="[id, name] in names" :key="id" :label="name" :value="id" />
          </ElSelect>
        </div>
        <div>
          <label for="directory-status">{{ label }}状态</label>
          <ElSelect
            id="directory-status"
            v-model="status"
            :aria-label="label + '状态'"
            placeholder="全部状态"
            :empty-values="[null, undefined]"
            ><ElOption label="全部状态" value="" /><ElOption label="启用" value="1" /><ElOption
              label="停用"
              value="0"
          /></ElSelect>
        </div>
        <div class="actions">
          <ElButton class="query" :icon="Search" native-type="submit">查询</ElButton>
          <ElButton :icon="RefreshLeft" @click="search(true)">重置</ElButton>
        </div>
      </form>
      <p v-if="departmentError" role="alert">
        {{ departmentError }} <ElButton @click="loadDepartments">重新加载部门</ElButton>
      </p>
    </section>
    <section class="panel records">
      <h2 ref="listHeading" tabindex="-1">
        <ElIcon><component :is="roles ? User : OfficeBuilding" /></ElIcon>{{ label }}列表
      </h2>
      <p v-if="loading" role="status">{{ result ? '正在刷新…' : '正在加载…' }}</p>
      <p v-else-if="error" role="alert">
        {{ error }} <ElButton @click="load(page)">重试</ElButton>
      </p>
      <template v-else-if="result">
        <div class="scroll" tabindex="0" :aria-label="label + '列表'">
          <table :aria-label="label + '列表'">
            <thead>
              <tr>
                <th>{{ label }}名称</th>
                <th v-if="roles">所属部门</th>
                <th>说明</th>
                <th>状态</th>
                <th>更新时间</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="row in result.items"
                :key="row.id"
                :class="{ current: selected === row.id }"
              >
                <td>
                  <strong>{{ row.name }}</strong>
                </td>
                <td v-if="'department_id' in row" data-label="所属部门">
                  {{ names.get(row.department_id) ?? 'ID ' + row.department_id }}
                </td>
                <td data-label="说明">{{ row.description || '—' }}</td>
                <td class="state-cell">
                  <span class="state" :class="{ active: row.status }">{{
                    row.status ? '启用' : '停用'
                  }}</span>
                </td>
                <td class="num-tabular" data-label="更新时间">{{ formatTime(row.updated_at) }}</td>
                <td>
                  <SystemActionButton
                    action="详情"
                    :data-detail="row.id"
                    @click="selected = row.id"
                  />
                  <ElButton
                    v-if="'department_id' in row"
                    link
                    type="primary"
                    @click="
                      router.push({
                        name: 'admin-users',
                        query: { department_id: row.department_id, role_id: row.id },
                      })
                    "
                    >查看成员</ElButton
                  >
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-if="!result.items.length">
          {{ filters.department || filters.status ? '没有匹配的' + label : '暂无' + label }}
        </p>
        <footer>
          共 {{ result.total }} 条<ElTooltip content="上一页" :trigger-keys="[]"
            ><ElButton
              :disabled="page === 1"
              aria-label="上一页"
              :icon="ArrowLeft"
              @click="load(page - 1)" /></ElTooltip
          >第 {{ page }} 页<ElTooltip content="下一页" :trigger-keys="[]"
            ><ElButton
              :disabled="page * 20 >= result.total"
              aria-label="下一页"
              :icon="ArrowRight"
              @click="load(page + 1)"
          /></ElTooltip>
        </footer>
      </template>
    </section>
    <DirectoryDialog
      v-if="selected !== undefined"
      :kind="kind"
      :target="selected"
      :departments="departments"
      @closed="closeDialog"
      @refresh="load(selected ? page : 1)"
    />
  </div>
</template>
<style scoped lang="scss">
.directory-list {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  container-type: inline-size;
}
@media (min-width: 1540px) {
  :global(body:has(.directory-overlay.side) .directory-list.inspecting) {
    margin-right: 580px;
  }
}
header,
footer,
form,
.actions {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
header {
  justify-content: space-between;
  p {
    margin-top: 4px;
    color: var(--text-secondary);
    font-size: 13px;
  }
}
form {
  align-items: end;
  margin-top: 16px;
  gap: 16px;
}
form > div:not(.actions) {
  flex: 1 1 200px;
  max-width: 300px;
  min-width: 0;
}
label {
  display: block;
  margin-bottom: 6px;
  color: var(--text-primary);
  font-weight: 500;
}
.el-select {
  width: 100%;
}
.query:not(:disabled) {
  color: var(--color-action);
  border-color: var(--color-action);
}
.records {
  padding: 0;
  overflow: hidden;
  > p {
    padding: 24px;
    text-align: center;
    color: var(--text-secondary);
  }
  h2 {
    padding: 16px var(--card-padding);
  }
}
footer {
  padding: 14px var(--card-padding);
  justify-content: flex-end;
  font-size: 13px;
}
.scroll {
  overflow: auto;
}
table {
  width: 100%;
  min-width: 710px;
  border-collapse: separate;
  border-spacing: 0;
  text-align: left;
  font-size: 13px;
}
th,
td {
  padding: 8px 14px;
  border-bottom: 1px solid var(--border-subtle);
  max-width: 240px;
  overflow-wrap: anywhere;
  height: var(--table-row-height);
  background: var(--bg-surface);
  &:first-child {
    padding-left: var(--card-padding);
    color: var(--text-primary);
  }
  &:last-child {
    white-space: nowrap;
    text-align: right;
    position: sticky;
    right: 0;
    padding-right: var(--card-padding);
  }
}
th,
tr:hover td {
  background: var(--bg-row-hover);
}
th {
  height: var(--table-header-height);
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 500;
}
td.num-tabular {
  color: var(--text-secondary);
  width: 172px;
}
.current td {
  background: var(--color-primary-soft);
}
.current td:first-child {
  box-shadow: inset 3px 0 var(--color-primary);
}
td:last-child .el-button {
  margin-left: 12px;
}
@container (max-width: 645px) {
  form {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 12px;
  }
  form > div:not(.actions) {
    max-width: none;
  }
  .actions {
    grid-column: 1/-1;
  }
  th,
  td {
    padding: 10px;
  }
  th:last-child,
  td:last-child {
    padding-right: 10px;
  }
}
@container (max-width: 540px) {
  table,
  tbody {
    display: block;
    min-width: 0;
  }
  thead {
    position: absolute;
    clip-path: inset(50%);
    width: 1px;
    height: 1px;
    overflow: hidden;
  }
  tbody tr {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    align-items: center;
    gap: 8px;
    padding: 12px var(--card-padding);
    border-top: 1px solid var(--border-default);
  }
  tr.current {
    background: var(--color-primary-soft);
  }
  tbody tr td,
  tbody tr td:first-child,
  tbody tr td:last-child {
    position: static;
    padding: 0;
    width: auto;
    height: auto;
    max-width: none;
    border: none;
    background: transparent;
    box-shadow: none;
  }
  td.state-cell {
    grid-area: 1/2;
  }
  td[data-label],
  td:last-child {
    grid-column: 1/-1;
  }
  td[data-label] {
    width: 100%;
    display: grid;
    grid-template-columns: 68px minmax(0, 1fr);
    &::before {
      content: attr(data-label);
      color: var(--text-muted);
    }
  }
}
@container (max-width: 410px) {
  form {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
