<script setup lang="ts">
import { computed, ref, onMounted } from 'vue'
import { ElButton } from 'element-plus'
import AppDialog from '@/components/common/AppDialog.vue'
import { getLog, type LogDetail } from '@/api/operationLogs'
import { useAdminRead } from '@/composables/useAdminRead'
import { formatTime } from '@/utils/localTime'
import type { labels } from './query'
import LogResult from './LogResult.vue'

const props = defineProps<{ id: string; names: ReturnType<typeof labels> }>()
defineEmits<{ closed: [] }>()
const visible = ref(true)
const log = ref<LogDetail>()
const accountFieldNames = { real_name: '真实姓名', phone: '手机号', email: '邮箱' }
const createdAccount = computed(() => {
  const entry = log.value
  if (!entry?.success || entry.action !== 'admin_users.create') return null
  return entry.details && 'username' in entry.details ? entry.details : null
})
const { run, loading, error, cancel } = useAdminRead('该操作日志不存在或不可查看')
function load() {
  void run(
    (signal) => getLog(props.id, signal),
    (data) => {
      log.value = data
    },
  )
}
onMounted(load)
</script>
<template>
  <AppDialog
    title="操作详情"
    :width="620"
    v-model="visible"
    @close="cancel"
    @closed="$emit('closed')"
  >
    <p v-if="loading" role="status">正在加载详情…</p>
    <div v-else-if="error" role="alert">{{ error }} <ElButton @click="load">重试</ElButton></div>
    <div v-else-if="log" class="num-tabular">
      <h3>{{ names.action(log.action) }}<LogResult :success="log.success" /></h3>
      <p>{{ names.module(log.module) }}</p>
      <dl>
        <div>
          <dt>操作人</dt>
          <dd>{{ log.operator_name }}</dd>
        </div>
        <div>
          <dt>操作人 ID</dt>
          <dd>{{ log.operator_id }}</dd>
        </div>
        <div>
          <dt>操作时间（本地）</dt>
          <dd>{{ formatTime(log.created_at) }}</dd>
        </div>
        <div>
          <dt>IP 地址</dt>
          <dd>{{ log.ip_address || '未知' }}</dd>
        </div>
      </dl>
      <section v-if="!log.success">
        <h3>失败原因</h3>
        <p>
          {{
            log.details && 'error_message' in log.details
              ? log.details.error_message
              : '未记录失败原因'
          }}
        </p>
      </section>
      <section v-else-if="createdAccount">
        <h3>新账号信息</h3>
        <dl>
          <div>
            <dt>新账号 ID</dt>
            <dd>{{ createdAccount.id }}</dd>
          </div>
          <div>
            <dt>新账号用户名</dt>
            <dd>{{ createdAccount.username }}</dd>
          </div>
          <div>
            <dt>新账号姓名</dt>
            <dd>{{ createdAccount.real_name }}</dd>
          </div>
        </dl>
      </section>
      <section v-if="log.account">
        <h3>{{ log.success ? '账号变更' : '操作对象' }}</h3>
        <dl>
          <div>
            <dt>被操作账号 ID</dt>
            <dd>{{ log.account.id }}</dd>
          </div>
          <template v-if="log.success">
            <div v-if="log.account.changed_fields != null">
              <dt>修改字段</dt>
              <dd>
                {{
                  log.account.changed_fields.map((field) => accountFieldNames[field]).join('、') ||
                  '无'
                }}
              </dd>
            </div>
            <div v-if="log.account.is_admin != null">
              <dt>管理员身份</dt>
              <dd>{{ log.account.is_admin ? '是' : '否' }}</dd>
            </div>
            <div v-if="log.account.status != null">
              <dt>账号状态</dt>
              <dd>{{ log.account.status === 1 ? '启用' : '停用' }}</dd>
            </div>
          </template>
        </dl>
      </section>
      <section v-if="log.institution">
        <h3>医疗机构信息</h3>
        <dl>
          <div>
            <dt>机构 ID</dt>
            <dd>{{ log.institution.id }}</dd>
          </div>
          <div>
            <dt>机构编码</dt>
            <dd>{{ log.institution.institution_code }}</dd>
          </div>
          <div>
            <dt>机构名称</dt>
            <dd>{{ log.institution.institution_name }}</dd>
          </div>
        </dl>
      </section>
      <section v-if="log.disease">
        <h3>病种快照</h3>
        <dl>
          <div>
            <dt>病种 ID</dt>
            <dd>{{ log.disease.id }}</dd>
          </div>
          <div>
            <dt>启停状态</dt>
            <dd>
              {{
                log.disease.before_enabled === null
                  ? '新增'
                  : log.disease.before_enabled
                    ? '已启用'
                    : '已停用'
              }}
              → {{ log.disease.after_enabled ? '已启用' : '已停用' }}
            </dd>
          </div>
          <div>
            <dt>变更内容</dt>
            <dd>
              {{
                [
                  log.disease.name_changed && '名称',
                  log.disease.aliases_changed && '别名',
                  log.disease.keywords_changed && '检索词',
                  log.disease.before_enabled !== log.disease.after_enabled && '启停状态',
                ]
                  .filter(Boolean)
                  .join('、') || '无变化'
              }}
            </dd>
          </div>
        </dl>
      </section>
      <section v-if="log.source">
        <h3>数据源快照</h3>
        <dl>
          <div>
            <dt>数据源 ID</dt>
            <dd>{{ log.source.id }}</dd>
          </div>
          <div>
            <dt>配置版本</dt>
            <dd>v{{ log.source.before_version }} → v{{ log.source.after_version }}</dd>
          </div>
          <div>
            <dt>操作前 API 域名</dt>
            <dd>{{ log.source.before_host ?? '未知' }}</dd>
          </div>
          <div>
            <dt>操作后 API 域名</dt>
            <dd>{{ log.source.after_host ?? '未知' }}</dd>
          </div>
          <div>
            <dt>操作前官网域名</dt>
            <dd>{{ log.source.before_website ?? '未知' }}</dd>
          </div>
          <div>
            <dt>操作后官网域名</dt>
            <dd>{{ log.source.after_website ?? '未知' }}</dd>
          </div>
          <div>
            <dt>启停状态</dt>
            <dd>
              {{ log.source.before_enabled ? '已启用' : '已停用' }} →
              {{ log.source.after_enabled ? '已启用' : '已停用' }}
            </dd>
          </div>
          <div>
            <dt>超时</dt>
            <dd>{{ log.source.before_timeout }} 秒 → {{ log.source.after_timeout }} 秒</dd>
          </div>
          <div v-if="log.action === 'literature_sources.update'">
            <dt>修改字段</dt>
            <dd>
              {{
                [
                  log.source.api_changed && 'API 基址',
                  log.source.website_changed && '官网',
                  log.source.name_changed && '名称',
                  log.source.remark_changed && '备注',
                  log.source.before_timeout !== log.source.after_timeout && '超时',
                ]
                  .filter(Boolean)
                  .join('、') || '无'
              }}
            </dd>
          </div>
        </dl>
      </section>
      <section v-if="log.directory">
        <h3>{{ log.module === 'roles' ? '角色' : '部门' }}变更</h3>
        <dl>
          <div>
            <dt>对象 ID</dt>
            <dd>{{ log.directory.id }}</dd>
          </div>
          <div v-if="log.directory.name">
            <dt>名称</dt>
            <dd>{{ log.directory.name }}</dd>
          </div>
          <div v-if="log.directory.status != null">
            <dt>状态</dt>
            <dd>{{ log.directory.status ? '启用' : '停用' }}</dd>
          </div>
          <div v-if="log.directory.changed_fields">
            <dt>变更字段</dt>
            <dd>
              {{
                log.directory.changed_fields
                  .map((x) => (x === 'name' ? '名称' : '说明'))
                  .join('、') || '无'
              }}
            </dd>
          </div>
          <div v-if="log.directory.added">
            <dt>新增权限</dt>
            <dd>{{ log.directory.added.join('、') || '无' }}</dd>
          </div>
          <div v-if="log.directory.removed">
            <dt>移除权限</dt>
            <dd>{{ log.directory.removed.join('、') || '无' }}</dd>
          </div>
        </dl>
      </section>
      <section v-if="log.membership">
        <h3>账号归属变更</h3>
        <dl>
          <div>
            <dt>账号 ID</dt>
            <dd>{{ log.membership.id }}</dd>
          </div>
          <div>
            <dt>新增部门 ID</dt>
            <dd>{{ log.membership.added_departments.join('、') || '无' }}</dd>
          </div>
          <div>
            <dt>移除部门 ID</dt>
            <dd>{{ log.membership.removed_departments.join('、') || '无' }}</dd>
          </div>
          <div>
            <dt>新增角色 ID</dt>
            <dd>{{ log.membership.added_roles.join('、') || '无' }}</dd>
          </div>
          <div>
            <dt>移除角色 ID</dt>
            <dd>{{ log.membership.removed_roles.join('、') || '无' }}</dd>
          </div>
        </dl>
      </section>
      <section
        v-if="
          log.success &&
          !createdAccount &&
          !log.account &&
          !log.source &&
          !log.disease &&
          !log.institution &&
          !log.directory &&
          !log.membership
        "
      >
        <p>本次操作无额外业务详情</p>
      </section>
      <dl class="ids">
        <div>
          <dt>日志 ID</dt>
          <dd>{{ log.id }}</dd>
        </div>
        <div>
          <dt>请求 ID</dt>
          <dd>{{ log.request_id }}</dd>
        </div>
      </dl>
    </div>
    <template #footer><ElButton @click="visible = false">关闭</ElButton></template>
  </AppDialog>
</template>
<style scoped lang="scss">
h3 {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  color: var(--text-primary);
  font-size: 16px;
  margin: 0 0 4px;
}
dl {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
  margin: 16px 0 0;
}
dd {
  margin: 3px 0 0;
  color: var(--text-primary);
}
dt,
p {
  color: var(--text-secondary);
  font-size: 13px;
}
section,
.ids {
  border-top: 1px solid var(--border-default);
  padding-top: 16px;
  margin-top: 16px;
}
.ids dd {
  font: 13px var(--font-mono);
}
.num-tabular {
  overflow-wrap: anywhere;
}
@media (max-width: 600px) {
  dl {
    grid-template-columns: minmax(0, 1fr);
    gap: 8px;
  }
  dl div {
    display: grid;
    grid-template-columns: 7em minmax(0, 1fr);
    align-items: baseline;
    gap: 6px;
  }
}
</style>
