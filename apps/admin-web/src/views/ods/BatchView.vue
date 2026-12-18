<script setup lang="ts">
import { onMounted } from 'vue'
import ImportActions from './ImportActions.vue'
import { ElButton } from 'element-plus'
import { getBatch, listFiles, type Schema } from '@/api/ods'
import { dateTime, num, useRead } from './read'
import ReadState from './ReadState.vue'
import StatusTag from './StatusTag.vue'
import PagedList from './PagedList.vue'
const props = defineProps<{ id: string }>()
const emit = defineEmits<{ changed: [] }>()
function refresh() {
  load()
  emit('changed')
}
const { data: b, loading, error, run } = useRead<Schema['BatchDetail']>()
function load() {
  void run((s) => getBatch(props.id, s))
}
onMounted(load)
</script>
<template>
  <ReadState :loading="loading" :error="error" @retry="load">
    <template v-if="b">
      <header class="spread">
        <div>
          <div class="line">
            <h1>{{ b.batch_name || '未命名批次' }}</h1>
            <StatusTag :status="b.status" />
          </div>
          <p>
            {{ b.batch_no }} · {{ b.institution_name }} · {{ b.created_by }} 于
            {{ dateTime(b.created_at) }}（北京）上传
          </p>
        </div>
        <div class="line">
          <ImportActions :item="b" @refresh="refresh" /><ElButton @click="load">刷新</ElButton>
        </div>
      </header>
      <div class="panel">
        <div class="spread">
          <div>
            数据范围<strong
              >{{ b.data_start_date || '未声明' }} 至 {{ b.data_end_date || '未声明' }}</strong
            >
          </div>
          <div>
            有效文件<strong>{{ num(b.file_count) }} 份</strong>
          </div>
          <div>
            已识别行数<strong>{{ num(b.total_rows) }}</strong>
          </div>
          <div>
            成功行数<strong>{{ num(b.success_rows) }}</strong>
          </div>
          <div>
            未解决失败行<strong>{{ num(b.failed_rows) }}</strong>
          </div>
        </div>
        <p v-if="b.remark" class="note">备注 {{ b.remark }}</p>
      </div>
      <section class="panel flush">
        <h2 class="pad">批次文件</h2>
        <!-- @vue-generic {Schema['FileRow']} -->
        <PagedList label="批次文件列表" :load="(q, s) => listFiles(id, q, s)" v-slot="{ items }">
          <table>
            <thead>
              <tr>
                <th>文件名称</th>
                <th>导入状态</th>
                <th class="num">工作表</th>
                <th class="num">成功行</th>
                <th class="num">失败行</th>
                <th class="end">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="f in items" :key="f.id">
                <td class="wrap">
                  {{ f.file_name }}<small>{{ num(f.file_size) }} 字节</small>
                </td>
                <td><StatusTag :status="f.status" /> <span v-if="f.voided_at">已作废</span></td>
                <td class="num">{{ f.sheet_count }}</td>
                <td class="num">{{ num(f.success_rows) }}</td>
                <td class="num">{{ num(f.failed_rows) }}</td>
                <td class="end">
                  <ElButton
                    link
                    type="primary"
                    @click="$router.push({ query: { batch: id, file: f.id } })"
                    >文件详情</ElButton
                  ><ElButton
                    link
                    type="primary"
                    @click="$router.push({ query: { batch: id, file: f.id, view: 'raw' } })"
                    >原始数据</ElButton
                  >
                </td>
              </tr>
            </tbody>
          </table>
        </PagedList>
      </section>
    </template>
  </ReadState>
</template>
