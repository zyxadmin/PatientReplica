<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { ElButton } from 'element-plus'
import AppDialog from '@/components/common/AppDialog.vue'
import { getInstitution, type InstitutionDetail } from '@/api/medicalInstitutions'
import { useAdminRead } from '@/composables/useAdminRead'
import { types, grade, formatTime, locationOf } from './institution'
import InstitutionStatus from './InstitutionStatus.vue'

const props = defineProps<{ id: string }>()
defineEmits<{ closed: [] }>()
const visible = ref(true)
const info = ref<InstitutionDetail>()
const { run, loading, error, cancel } = useAdminRead('医疗机构不存在')
function load() {
  void run(
    (signal) => getInstitution(props.id, signal),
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
    title="医疗机构详情"
    :width="600"
    @close="cancel"
    @closed="$emit('closed')"
  >
    <p v-if="loading" role="status">正在加载详情…</p>
    <div v-else-if="error" role="alert">{{ error }} <ElButton @click="load">重试</ElButton></div>
    <template v-else-if="info">
      <div class="summary">
        <h2>{{ info.institution_name }}</h2>
        <InstitutionStatus :status="info.status" />
      </div>
      <code>{{ info.institution_code }}</code>
      <dl class="num-tabular">
        <div>
          <dt>机构类型</dt>
          <dd>{{ types[info.institution_type] ?? '未知' }}</dd>
        </div>
        <div>
          <dt>医院等级</dt>
          <dd>{{ grade(info.hospital_grade) }}</dd>
        </div>
        <div class="full">
          <dt>所在地区</dt>
          <dd>{{ locationOf(info) }}</dd>
        </div>
        <div>
          <dt>联系人</dt>
          <dd>{{ info.contact_name || '—' }}</dd>
        </div>
        <div>
          <dt>联系电话</dt>
          <dd>{{ info.contact_phone || '—' }}</dd>
        </div>
        <div class="full">
          <dt>备注</dt>
          <dd>{{ info.remark || '—' }}</dd>
        </div>
        <div>
          <dt>创建时间（北京时间）</dt>
          <dd>{{ formatTime(info.created_at) }}</dd>
        </div>
        <div>
          <dt>最后修改时间（北京时间）</dt>
          <dd>{{ formatTime(info.updated_at) }}</dd>
        </div>
      </dl>
    </template>
    <template #footer><ElButton @click="visible = false">关闭</ElButton></template>
  </AppDialog>
</template>
<style scoped lang="scss">
.summary {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 4px;
}
code,
dt {
  color: var(--text-muted);
  font-size: 13px;
}
dl {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 200px), 1fr));
  gap: 16px;
  margin: 18px 0 0;
  padding-top: 16px;
  border-top: 1px solid var(--border-default);
}
.full {
  grid-column: 1/-1;
}
dd {
  margin: 4px 0 0;
  white-space: pre-wrap;
  color: var(--text-primary);
}
</style>
