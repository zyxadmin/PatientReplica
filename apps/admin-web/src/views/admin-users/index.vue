<script setup lang="ts">
import SystemActionButton from '@/components/common/SystemActionButton.vue'
import { useRoute, useRouter } from 'vue-router'
import { id } from '@/utils/query'
import { display, useDirectoryOptions } from './useDirectoryOptions'
import { computed, defineAsyncComponent, onMounted, ref } from 'vue'
import {
  ElButton,
  ElIcon,
  ElInput,
  ElSelect,
  ElOption,
  ElDatePicker,
  ElConfigProvider,
} from 'element-plus'
import 'element-plus/es/components/input/style/css'
import 'element-plus/es/components/date-picker/style/css'
import 'element-plus/es/components/select/style/css'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import {
  Search,
  RefreshLeft,
  Plus,
  ArrowDown,
  User,
  Postcard,
  Sort,
  Top,
  Bottom,
  ArrowLeft,
  ArrowRight,
} from '@element-plus/icons-vue'
import { listAdmins, type AdminPage, type AdminQuery } from '@/api/adminUsers'
import { useAuthStore } from '@/stores/useAuthStore'
import { emptyFilters, formatTime, toQuery, validate } from './query'
import { useAdminRead } from '@/composables/useAdminRead'
import AccountStatus from './AccountStatus.vue'
import AdminSelect from '@/components/common/AdminSelect.vue'
import AdminDetailDialog from './AdminDetailDialog.vue'

const AccountActions = defineAsyncComponent(() => import('@/views/account/index.vue'))
const creating = ref(false)
const route = useRoute(),
  router = useRouter()
const {
  departments,
  roles,
  error: optionsError,
  loading: optionsLoading,
  loadOptions,
} = useDirectoryOptions()
const departmentSearch = ref('')
const matchingDepartments = computed(() => {
  const keyword = departmentSearch.value.trim().toLowerCase()
  return departments.value.filter((d) => d.name.toLowerCase().includes(keyword))
})
const expanded = ref(false)
const auth = useAuthStore()
const draft = ref(emptyFilters())
const choices = computed(() =>
  roles.value.filter(
    (x) => !draft.value.department_id || draft.value.department_id === x.department_id,
  ),
)
function byDepartment(value: string) {
  draft.value.department_id = value
  draft.value.role_id = ''
  search()
}
function roleName(job: (typeof roles.value)[number]) {
  const unit = departments.value.find((d) => d.id === job.department_id)
  return (
    (draft.value.department_id ? '' : (unit ? display(unit) : job.department_id) + ' / ') +
    display(job)
  )
}
const advancedCount = computed(() => {
  const { phone, email, created_by, start, end, identity } = draft.value
  return [phone.trim(), email.trim(), created_by, start || end, identity].filter(Boolean).length
})
const invalid = ref('')
const filters = ref<AdminQuery>({})
const filtered = computed(() => Object.values(filters.value).some((v) => v != null && v !== ''))
const page = ref(1)
const pageSize = ref(10)
const sortBy = ref<'created_at' | 'username'>('created_at')
const order = ref<'asc' | 'desc'>('desc')
const result = ref<AdminPage>()
const { loading, error, run } = useAdminRead()
const pages = computed(() => Math.max(1, Math.ceil((result.value?.total ?? 0) / pageSize.value)))
type Row = AdminPage['items'][number]
const selected = ref<{ id: string; action: 'detail' | 'edit' | 'status'; status: number }>()
let trigger: globalThis.HTMLElement | undefined

function load(n: number) {
  page.value = n
  const params = {
    ...filters.value,
    page: n,
    page_size: pageSize.value,
    sort_by: sortBy.value,
    sort_order: order.value,
  }
  void run(
    (signal) => listAdmins(params, signal),
    (data) => {
      if (!data.items.length && n > 1 && (n - 1) * pageSize.value >= data.total) {
        load(Math.max(1, Math.ceil(data.total / pageSize.value)))
        return
      }
      result.value = data
    },
  )
}
onMounted(() => {
  const { department_id, role_id } = route.query
  if (typeof department_id === 'string' && id(department_id))
    draft.value.department_id = department_id
  if (typeof role_id === 'string' && id(role_id)) draft.value.role_id = role_id
  filters.value = toQuery(draft.value)
  load(1)
})
function onCreateClosed(created = false) {
  creating.value = false
  if (created) load(1)
}
function outsideDateRange(date: Date) {
  return date.getFullYear() < 1000 || date.getFullYear() > 9999
}
function outsideEndRange(date: Date) {
  // 结束日还要转换成次日零点。
  return outsideDateRange(date) || date >= new Date(9999, 11, 31)
}
function search() {
  invalid.value = validate(draft.value)
  if (invalid.value) {
    expanded.value = true
    return
  }
  const { department_id, role_id } = draft.value
  void router.replace({
    query: { department_id: department_id || undefined, role_id: role_id || undefined },
  })
  filters.value = toQuery(draft.value)
  load(1)
}
function reset() {
  departmentSearch.value = ''
  draft.value = emptyFilters()
  sortBy.value = 'created_at'
  order.value = 'desc'
  pageSize.value = 10
  search()
}
function sort(key: typeof sortBy.value) {
  order.value = sortBy.value === key && order.value === 'asc' ? 'desc' : 'asc'
  sortBy.value = key
  load(1)
}
function sorting(key: typeof sortBy.value) {
  return sortBy.value !== key ? 'none' : order.value === 'asc' ? 'ascending' : 'descending'
}
function show(row: Row, action: 'detail' | 'edit' | 'status', e: globalThis.MouseEvent) {
  if (e.currentTarget instanceof globalThis.HTMLElement) trigger = e.currentTarget
  selected.value = { id: row.id, action, status: row.status }
}
function close(changed: boolean) {
  selected.value = undefined
  trigger?.focus()
  trigger = undefined
  if (changed) load(page.value)
}
</script>
<template>
  <div v-if="auth.isAdmin" class="directory">
    <header class="heading">
      <div>
        <h1>账号管理</h1>
        <p class="num-tabular">
          <template v-if="result && !loading && !error"
            >{{ filtered ? '匹配' : '共' }} {{ result.total }} 位系统成员</template
          >
        </p>
      </div>
      <ElButton type="primary" :icon="Plus" @click="creating = true">新增账号</ElButton>
    </header>
    <div class="split">
      <section class="panel groups" aria-label="部门筛选">
        <h2>部门</h2>
        <ElInput
          v-model="departmentSearch"
          class="department-search"
          :prefix-icon="Search"
          placeholder="搜索部门"
          aria-label="搜索部门"
          clearable
        />
        <button type="button" :aria-pressed="!draft.department_id" @click="byDepartment('')">
          全部部门
        </button>
        <p v-if="optionsLoading">正在加载…</p>
        <p v-else-if="optionsError" role="alert">
          {{ optionsError }} <ElButton @click="loadOptions">重试</ElButton>
        </p>
        <p v-else-if="departmentSearch.trim() && !matchingDepartments.length" role="status">
          未找到匹配的部门
        </p>
        <button
          v-for="d in matchingDepartments"
          :key="d.id"
          type="button"
          :aria-pressed="draft.department_id === d.id"
          @click="byDepartment(d.id)"
        >
          {{ display(d) }}
        </button>
      </section>
      <section class="panel results" aria-label="账号列表">
        <ElConfigProvider :locale="zhCn">
          <form autocomplete="off" @submit.prevent="search">
            <div class="toolbar">
              <ElInput
                v-model="draft.username"
                aria-label="用户名"
                clearable
                maxlength="50"
                :prefix-icon="User"
                placeholder="用户名"
              />
              <ElInput
                v-model="draft.real_name"
                aria-label="真实姓名"
                clearable
                maxlength="50"
                :prefix-icon="Postcard"
                placeholder="真实姓名"
              />
              <ElSelect
                v-model="draft.status"
                aria-label="账号状态"
                :empty-values="[null, undefined]"
                placeholder="账号状态"
              >
                <ElOption label="全部状态" value="" />
                <ElOption label="启用" value="1" />
                <ElOption label="禁用" value="0" />
              </ElSelect>
              <ElSelect
                v-model="draft.role_id"
                aria-label="角色筛选"
                filterable
                clearable
                :loading="optionsLoading"
                placeholder="全部角色"
                :value-on-clear="''"
              >
                <ElOption
                  v-for="job in choices"
                  :key="job.id"
                  :value="job.id"
                  :label="roleName(job)"
                />
              </ElSelect>
              <div class="actions">
                <ElButton type="primary" native-type="submit" :icon="Search" :loading="loading"
                  >查询</ElButton
                >
                <ElButton :icon="RefreshLeft" @click="reset">重置</ElButton>
                <button
                  class="advanced-toggle"
                  type="button"
                  aria-controls="advanced-filters"
                  :aria-expanded="expanded"
                  @click="expanded = !expanded"
                >
                  高级筛选<span v-if="advancedCount" class="counter num-tabular">{{
                    advancedCount
                  }}</span>
                  <ElIcon><ArrowDown /></ElIcon>
                </button>
              </div>
            </div>
            <div id="advanced-filters" class="advanced" :class="{ expanded }" :inert="!expanded">
              <div class="clip">
                <div class="fields">
                  <div>
                    <label for="admin-phone">手机号</label>
                    <ElInput
                      id="admin-phone"
                      v-model="draft.phone"
                      clearable
                      inputmode="tel"
                      placeholder="输入完整手机号"
                    />
                  </div>
                  <div>
                    <label for="admin-email">邮箱</label>
                    <ElInput
                      id="admin-email"
                      v-model="draft.email"
                      clearable
                      inputmode="email"
                      placeholder="输入完整邮箱"
                    />
                  </div>
                  <div>
                    <span>创建人</span><AdminSelect label="创建人" v-model="draft.created_by" />
                  </div>
                  <div>
                    <span>创建时间</span>
                    <div class="dates">
                      <ElDatePicker
                        v-model="draft.start"
                        :disabled-date="outsideDateRange"
                        type="date"
                        value-format="YYYY-MM-DD"
                        :value-on-clear="''"
                        aria-label="开始日期"
                        placeholder="开始日期"
                      />
                      <span>至</span>
                      <ElDatePicker
                        v-model="draft.end"
                        :disabled-date="outsideEndRange"
                        type="date"
                        value-format="YYYY-MM-DD"
                        :value-on-clear="''"
                        aria-label="结束日期"
                        placeholder="结束日期"
                      />
                    </div>
                  </div>
                  <div>
                    <span>账号身份</span>
                    <ElSelect
                      v-model="draft.identity"
                      class="identity-filter"
                      aria-label="账号身份"
                      :empty-values="[null, undefined]"
                    >
                      <ElOption label="全部身份" value="" />
                      <ElOption label="普通账号" value="regular" />
                      <ElOption label="管理员" value="admin" />
                    </ElSelect>
                  </div>
                </div>
              </div>
            </div>
            <p v-if="invalid" class="invalid" role="alert">{{ invalid }}</p>
          </form>
        </ElConfigProvider>
        <div class="scroll" tabindex="0" aria-label="账号列表，可横向滚动">
          <table :aria-busy="loading">
            <thead>
              <tr>
                <th :aria-sort="sorting('username')">
                  <button aria-label="用户名排序" @click="sort('username')">
                    姓名 / 用户名
                    <ElIcon
                      ><Sort v-if="sortBy !== 'username'" /><Top
                        v-else-if="order === 'asc'" /><Bottom v-else
                    /></ElIcon>
                  </button>
                </th>
                <th>手机号 / 邮箱</th>
                <th>角色 / 部门</th>
                <th>状态</th>
                <th>创建人</th>
                <th :aria-sort="sorting('created_at')">
                  <button aria-label="创建时间排序" @click="sort('created_at')">
                    创建时间
                    <ElIcon
                      ><Sort v-if="sortBy !== 'created_at'" /><Top
                        v-else-if="order === 'asc'" /><Bottom v-else
                    /></ElIcon>
                  </button>
                </th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody v-if="!loading && !error">
              <tr v-for="user in result?.items" :key="user.id">
                <td>
                  <div class="identity">
                    <span class="initial" aria-hidden="true">{{
                      Array.from(user.real_name.trim())[0]
                    }}</span>
                    <div>
                      <strong>{{ user.real_name }}</strong><span class="secondary account">{{
                        user.username
                      }}</span>
                    </div>
                  </div>
                </td>
                <td>
                  <div class="phone num-tabular">{{ user.phone }}</div>
                  <span class="secondary" :class="{ missing: !user.email }">{{
                    user.email ?? '未填写'
                  }}</span>
                </td>
                <td>
                  <template v-if="user.is_admin"
                    >管理员<span class="secondary">管理</span></template
                  >
                  <template v-else-if="!user.departments.length"
                    >未分配角色<span class="secondary">未分配部门</span></template
                  >
                  <template v-else>
                    <div
                      v-for="department in user.departments"
                      :key="department.id"
                      class="membership"
                    >
                      <span>{{ department.roles.map(display).join('、') || '未分配角色' }}</span>
                      <span class="secondary">{{ display(department) }}</span>
                    </div>
                  </template>
                </td>
                <td><AccountStatus :status="user.status" /></td>
                <td>{{ user.created_by_name ?? '—' }}</td>
                <td>
                  <time :datetime="user.created_at">{{ formatTime(user.created_at) }}</time>
                </td>
                <td>
                  <div class="row-actions">
                    <SystemActionButton action="详情" @click="show(user, 'detail', $event)" />
                    <SystemActionButton action="编辑" @click="show(user, 'edit', $event)" />
                    <SystemActionButton
                      :action="user.status ? '停用' : '启用'"
                      :disabled="user.id === auth.user?.id"
                      :title="user.id === auth.user?.id ? '不能停用自己' : undefined"
                      @click="show(user, 'status', $event)"
                    />
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-if="loading" class="feedback" role="status">
          {{ result ? '正在刷新…' : '正在加载账号…' }}
        </div>
        <div v-else-if="error" class="feedback" role="alert">
          <p>查询失败，{{ error }}</p>
          <ElButton @click="load(page)">重试</ElButton>
        </div>
        <div v-else-if="!result?.items.length" class="feedback" role="status">
          <p>{{ filtered ? '未找到匹配的账号' : '暂无管理员或普通账号' }}</p>
          <ElButton v-if="filtered" @click="reset">重置筛选</ElButton>
        </div>
        <footer v-if="!error" class="num-tabular">
          <span>共 {{ result?.total ?? '—' }} 条</span>
          <ElSelect class="size" v-model="pageSize" aria-label="每页条数" @change="load(1)">
            <ElOption :value="10" label="10 条 / 页" />
            <ElOption :value="20" label="20 条 / 页" />
          </ElSelect>
          <div class="pager">
            <ElButton
              aria-label="上一页"
              :icon="ArrowLeft"
              :disabled="loading || page <= 1"
              @click="load(page - 1)"
            />
            <span>第 {{ page }} 页 / {{ pages }}</span>
            <ElButton
              aria-label="下一页"
              :icon="ArrowRight"
              :disabled="loading || page >= pages"
              @click="load(page + 1)"
            />
          </div>
        </footer>
      </section>
    </div>
    <AccountActions v-if="creating" action="create" @closed="onCreateClosed" />
    <AdminDetailDialog v-if="selected" v-bind="selected" @closed="close" />
  </div>
</template>
<style scoped lang="scss" src="./directory.scss"></style>
