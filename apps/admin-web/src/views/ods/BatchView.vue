<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { active, usePoll } from './tracking'
import { ElButton } from 'element-plus'
import { getBatch, listFiles, type Schema } from '@/api/ods'
import { useAuthStore } from '@/stores/useAuthStore'
import type { VoidResult } from '@/api/ods/write'
import VoidAction from './VoidAction.vue'
import { voidState, isFile } from './voiding'
import { dateTime, num, useRead } from './read'
import ReadState from './ReadState.vue'
import StatusTag from './StatusTag.vue'
import PagedList from './PagedList.vue'
const props = defineProps<{ id: string }>()
const emit = defineEmits<{ changed: [] }>()
const revision = ref(0)
const poll = usePoll(refresh)
const { data: b, loading, error, run } = useRead<Schema['BatchDetail']>()
const auth = useAuthStore()
const voids = voidState(auth.user!)
function disposition(result?: VoidResult) {
  if (result && !isFile(result)) b.value = result
  revision.value++
  emit('changed')
  void load()
}
function refresh() {
  void load(true)
}
async function load(update = false) {
  poll.stop()
  const batch = await run(async (s) => {
    const item = await getBatch(props.id, s)
    if (voids.confirmed(props.id) && item.status !== 6) throw new Error()
    if (item.status === 6) voids.done(item)
    return item
  }, true)
  if (!batch) return
  if (active(batch.status)) poll.schedule(15000)
  if (update) {
    revision.value++
    emit('changed')
  }
}
onMounted(() => load())
</script>
<template>
  <ReadState :loading="!b && loading" :error="b ? '' : error" @retry="refresh">
    <template v-if="b">
      <header class="spread">
        <div>
          <div class="line">
            <h1>{{ auth.canReadRecords ? b.batch_name || '未命名批次' : b.batch_no }}</h1>
            <StatusTag :status="b.status" />
          </div>
          <p>
            <template v-if="auth.canReadRecords">{{ b.batch_no }} · </template
            >{{ b.institution_name }} · {{ b.created_by }} 于
            {{ dateTime(b.created_at) }}（北京）上传
          </p>
        </div>
        <div class="line">
          <VoidAction
            v-if="auth.canVoid"
            :item="b"
            :disabled="loading || !!error"
            @changed="disposition"
          />
          <ElButton :loading="loading" @click="refresh">刷新</ElButton>
        </div>
      </header>
      <p v-if="error" role="alert">当前显示上次结果，刷新失败。{{ error }}</p>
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
        <p v-if="auth.canReadRecords && b.remark" class="note">备注 {{ b.remark }}</p>
      </div>
      <section class="panel flush">
        <h2 class="pad">批次文件</h2>
        <p v-if="b.status === 6" class="notice">
          以下为历史导入结果，不再计入有效统计。可进入文件详情查看作废记录。
        </p>
        <!-- @vue-generic {Schema['FileRow']} -->
        <PagedList
          label="批次文件列表"
          :refresh-key="revision"
          :load="(q, s) => listFiles(id, q, s)"
          v-slot="{ items }"
        >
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
                    v-if="auth.canReadRecords"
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
