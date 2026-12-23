<script setup lang="ts">
import { ref } from 'vue'
import { ElButton, ElOption } from 'element-plus'
import { ArrowDown, ArrowUp, Search, RefreshLeft } from '@element-plus/icons-vue'
import { listBatches, type BatchQuery } from '@/api/ods'
import { states, dateTime, num } from './read'
import StatusTag from './StatusTag.vue'
import FilterSelect from './FilterSelect.vue'
import InstitutionPicker from './InstitutionPicker.vue'
import PagedList from './PagedList.vue'
import { useAuthStore } from '@/stores/useAuthStore'
defineProps<{ refreshKey: number }>()
defineEmits<{ detail: [id: string] }>()
const auth = useAuthStore()
const draft = ref<BatchQuery>({}),
  applied = ref<BatchQuery>({}),
  more = ref(false),
  invalid = ref(''),
  revision = ref(0)
function search(reset = false) {
  if (reset) {
    draft.value = {}
    more.value = false
  }
  const q = draft.value
  invalid.value = ''
  if (q.data_start_date && q.data_end_date && q.data_start_date > q.data_end_date)
    invalid.value = '数据起日不能晚于止日'
  if (q.created_at_start && q.created_at_end && q.created_at_start > q.created_at_end)
    invalid.value = '上传起日不能晚于止日'
  if (invalid.value) {
    more.value = true
    return
  }
  const end = q.created_at_end ? new Date(q.created_at_end + 'T00:00:00+08:00') : null
  if (end) end.setUTCDate(end.getUTCDate() + 1)
  applied.value = {
    ...q,
    batch_no: q.batch_no?.trim(),
    batch_name: auth.canReadRecords ? q.batch_name?.trim() : undefined,
    created_at_start: q.created_at_start ? q.created_at_start + 'T00:00:00+08:00' : undefined,
    created_at_end: end?.toISOString(),
  }
  revision.value++
}
function load(q: BatchQuery, s: globalThis.AbortSignal) {
  return listBatches({ ...applied.value, ...q }, s)
}
</script>
<template>
  <form class="filters" aria-label="批次筛选" autocomplete="off" @submit.prevent="search()">
    <label>批次号<input v-model="draft.batch_no" maxlength="40" placeholder="输入批次号" /></label>
    <label v-if="auth.canReadRecords"
      >批次名称<input v-model="draft.batch_name" maxlength="128" placeholder="输入名称"
    /></label>
    <div class="field">医疗机构<InstitutionPicker v-model="draft.institution_id" /></div>
    <FilterSelect v-model="draft.status" label="导入状态" all="全部状态">
      <ElOption v-for="(label, i) in states" :key="i" :value="i" :label="label">
        <StatusTag :status="i" />
      </ElOption>
    </FilterSelect>
    <template v-if="more">
      <label>数据起日<input type="date" v-model="draft.data_start_date" /></label
      ><label>数据止日<input type="date" v-model="draft.data_end_date" /></label>
      <label>上传起日（北京）<input type="date" v-model="draft.created_at_start" /></label
      ><label>上传止日（北京）<input type="date" v-model="draft.created_at_end" /></label>
    </template>
    <div class="actions">
      <span v-if="invalid" role="alert">{{ invalid }}</span>
      <ElButton
        link
        type="primary"
        :icon="more ? ArrowUp : ArrowDown"
        :aria-expanded="more"
        @click="more = !more"
        >{{ more ? '收起筛选' : '高级筛选' }}</ElButton
      >
      <ElButton :icon="RefreshLeft" @click="search(true)">重置</ElButton
      ><ElButton native-type="submit" type="primary" :icon="Search">查询</ElButton>
    </div>
  </form>
  <PagedList
    label="导入批次列表"
    :revision="revision"
    :refresh-key="refreshKey"
    :load="load"
    :empty="
      Object.values(applied).some((v) => v != null && v !== '')
        ? '没有匹配的导入批次，可重置筛选'
        : '暂无导入批次'
    "
    v-slot="{ items }"
  >
    <table>
      <thead>
        <tr>
          <th>{{ auth.canReadRecords ? '批次名称 / 编号' : '批次号' }}</th>
          <th>医疗机构</th>
          <th class="num">有效文件</th>
          <th class="num">成功行</th>
          <th class="num">失败行</th>
          <th>导入状态</th>
          <th>上传时间（北京）</th>
          <th class="end">操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="b in items" :key="b.id">
          <td class="wrap">
            <button class="name" @click="$emit('detail', b.id)">
              {{ auth.canReadRecords ? b.batch_name || '未命名批次' : b.batch_no }}</button><small
              v-if="auth.canReadRecords"
              >{{ b.batch_no }}</small
            >
          </td>
          <td class="wrap">{{ b.institution_name }}</td>
          <td class="num">{{ num(b.file_count) }}</td>
          <td class="num">{{ num(b.success_rows) }}</td>
          <td class="num" :class="{ danger: b.failed_rows }">{{ num(b.failed_rows) }}</td>
          <td><StatusTag :status="b.status" /></td>
          <td>{{ dateTime(b.created_at) }}</td>
          <td class="end">
            <ElButton link type="primary" @click="$emit('detail', b.id)">详情</ElButton>
          </td>
        </tr>
      </tbody>
    </table>
  </PagedList>
</template>
