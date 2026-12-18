<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { ElButton } from 'element-plus'
import AppDialog from '@/components/common/AppDialog.vue'
import { getAdmin, type AdminDetail } from '@/api/adminUsers'
import { formatTime } from './query'
import AccountStatus from './AccountStatus.vue'
import { useAdminRead } from '@/composables/useAdminRead'
const props = defineProps<{ id: string }>()
const emit = defineEmits<{ closed: [] }>()
const visible = ref(true)
const info = ref<AdminDetail>()
const { run, loading, error, cancel } = useAdminRead()
function load() {
  void run(
    (signal) => getAdmin(props.id, signal),
    (data) => {
      info.value = data
    },
  )
}
onMounted(load)
</script>
<template>
  <AppDialog
    v-model="visible"
    title="管理员详情"
    :width="620"
    @close="cancel"
    @closed="emit('closed')"
  >
    <p v-if="loading" role="status">正在加载详情…</p>
    <div v-else-if="error" role="alert">{{ error }} <ElButton @click="load">重试</ElButton></div>
    <div v-else-if="info" class="details num-tabular">
      <div class="summary">
        <span class="initial" aria-hidden="true">{{ Array.from(info.real_name.trim())[0] }}</span>
        <div>
          <div class="name">
            <h3>{{ info.real_name }}</h3>
            <AccountStatus :status="info.status" />
          </div>
          <p>用户名 {{ info.username }}</p>
        </div>
        <dl class="identifier">
          <dt>管理员 ID</dt>
          <dd>{{ info.id }}</dd>
        </dl>
      </div>
      <dl class="fields">
        <div>
          <dt>手机号</dt>
          <dd>{{ info.phone }}</dd>
        </div>
        <div>
          <dt>邮箱</dt>
          <dd>{{ info.email ?? '未填写' }}</dd>
        </div>
      </dl>
      <h3 class="records">账号记录</h3>
      <dl class="fields">
        <div>
          <dt>创建人</dt>
          <dd>{{ info.created_by_name ?? '未记录' }}</dd>
        </div>
        <div>
          <dt>创建人 ID</dt>
          <dd>{{ info.created_by ?? '—' }}</dd>
        </div>
      </dl>
      <dl class="fields dates">
        <div>
          <dt>创建时间</dt>
          <dd>{{ formatTime(info.created_at) }}</dd>
        </div>
        <div>
          <dt>更新时间</dt>
          <dd>{{ formatTime(info.updated_at) }}</dd>
        </div>
        <div>
          <dt>密码更新时间</dt>
          <dd>{{ formatTime(info.password_updated_at) }}</dd>
        </div>
      </dl>
    </div>
    <template #footer>
      <ElButton @click="visible = false">关闭</ElButton>
    </template>
  </AppDialog>
</template>
<style scoped lang="scss">
.details {
  display: grid;
  gap: 18px;
  color: var(--text-primary);
}
.summary {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 12px;
  p {
    margin-top: 2px;
    font-size: 13px;
    color: var(--text-secondary);
  }
}
.initial {
  display: grid;
  place-items: center;
  width: 48px;
  height: 48px;
  border-radius: 50%;
  background: var(--color-primary-soft);
  color: var(--color-action);
  border: 1px solid var(--border-highlight);
  font-weight: 600;
  font-size: 20px;
}
.name {
  display: flex;
  align-items: center;
  gap: 6px 10px;
  flex-wrap: wrap;
}
h3,
dl,
dd {
  margin: 0;
}
h3 {
  font-size: 18px;
  font-weight: 600;
}
.identifier {
  text-align: right;
}
.records {
  border-top: 1px solid var(--border-default);
  padding-top: 16px;
  font-size: 15px;
}
.fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}
.dates {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}
dt {
  margin-bottom: 4px;
  font-size: 12px;
  color: var(--text-muted);
}
@media (max-width: 600px) {
  .summary {
    grid-template-columns: auto minmax(0, 1fr);
  }
  .identifier {
    grid-column: 1 / -1;
    text-align: left;
  }
  .details,
  .fields {
    gap: 12px;
    grid-template-columns: minmax(0, 1fr);
  }
  .identifier,
  .fields > div {
    display: grid;
    grid-template-columns: 6em minmax(0, 1fr);
    gap: 8px;
  }
  dt {
    margin: 0;
    line-height: 21px;
  }
}
</style>
