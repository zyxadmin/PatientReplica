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
const createdAdmin = computed(() =>
  log.value?.action === 'admin_users.create' ? log.value.details : null,
)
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
      <section v-if="createdAdmin">
        <h3>新管理员信息</h3>
        <dl>
          <div>
            <dt>新管理员 ID</dt>
            <dd>{{ createdAdmin.id }}</dd>
          </div>
          <div>
            <dt>新管理员用户名</dt>
            <dd>{{ createdAdmin.username }}</dd>
          </div>
          <div>
            <dt>新管理员姓名</dt>
            <dd>{{ createdAdmin.real_name }}</dd>
          </div>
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
      <section v-if="!createdAdmin && !log.institution"><p>本次操作无额外业务详情</p></section>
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
