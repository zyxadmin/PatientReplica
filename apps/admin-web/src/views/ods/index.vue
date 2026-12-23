<script setup lang="ts">
import { computed, ref, onMounted, watch } from 'vue'
import { usePoll } from './tracking'
import { checkingNavigation } from '@/router'
import { useRouter, useRoute } from 'vue-router'
import { ElButton, ElConfigProvider, ElIcon } from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import { ArrowLeft, Files, Coin, Collection, Warning, Refresh } from '@element-plus/icons-vue'
import { getSummary, mockMode, odsId } from '@/api/ods'
import { useAuthStore } from '@/stores/useAuthStore'
import { useRead, dateTime, num } from './read'
import ReadState from './ReadState.vue'
import BatchList from './BatchList.vue'
import BatchView from './BatchView.vue'
import FileView from './FileView.vue'
import IssueList from './IssueList.vue'
import UploadBatch from './UploadBatch.vue'
const auth = useAuthStore(),
  route = useRoute(),
  router = useRouter()
const { run, data, error, loading } = useRead<Awaited<ReturnType<typeof getSummary>>>()
const revision = ref(0)
const poll = usePoll(refresh)
function refresh() {
  void summary()
  revision.value++
}
async function summary() {
  poll.stop()
  const d = await run(getSummary, true)
  if (d && !batch.value && !file.value && (d.waiting_task_count || d.running_task_count))
    poll.schedule(20000)
}
onMounted(() => {
  if (
    !checkingNavigation &&
    !auth.canReadRecords &&
    (['raw', 'patient', 'dictionary'].includes(String(route.query.view)) ||
      ['sheet', 'row', 'col'].some((k) => k in route.query))
  ) {
    const { batch, file, tab, view } = route.query
    void router.replace({ query: { batch, file, tab, view: view === 'issues' ? view : undefined } })
  }
  void summary()
})
const metrics = computed(() => {
  const d = data.value
  if (!d) return []
  return [
    [
      '导入批次',
      num(d.batch_count),
      '批',
      num(d.institution_count) + ' 家医疗机构',
      Collection,
      'info',
    ],
    [
      '有效文件',
      num(d.file_count),
      '份',
      num(d.business_sheet_count) + ' 张业务表',
      Files,
      'neutral',
    ],
    ['成功导入', num(d.success_rows), '行', '已识别 ' + num(d.total_rows) + ' 行', Coin, 'success'],
    [
      '未解决失败行',
      num(d.failed_rows),
      '行',
      '另有 ' + num(d.warning_count) + ' 条质量提示',
      Warning,
      'warning',
    ],
  ] as const
})
const batch = computed(() => (odsId(route.query.batch) ? route.query.batch : ''))
const file = computed(() => (odsId(route.query.file) ? route.query.file : ''))
const issues = computed(() => route.query.tab === 'issues')
watch(
  () => !!(batch.value || file.value),
  (detail) => {
    if (detail) poll.stop()
    else refresh()
  },
)
function home(tab = false) {
  void router.push({ name: 'ods', query: tab ? { tab: 'issues' } : {} })
}
function showBatch(id: string) {
  void router.push({ name: 'ods', query: { batch: id } })
}
</script>
<template>
  <ElConfigProvider v-if="auth.user" :locale="zhCn">
    <div class="ods num-tabular">
      <div v-if="mockMode" class="mock">开发预览 · 仅使用虚构数据</div>
      <div v-show="!batch && !file" class="stack">
        <header class="spread">
          <div>
            <h1>原始数据管理</h1>
            <p>按批次查看导入进度与异常</p>
          </div>
          <UploadBatch
            v-if="auth.canUpload && !batch && !file"
            @changed="refresh"
            @detail="showBatch"
          />
        </header>
        <ReadState :loading="!data && loading" :error="error" @retry="summary">
          <section class="metrics" aria-label="有效数据概览">
            <article
              v-for="[title, value, unit, hint, icon, tone] in metrics"
              :key="title"
              :data-tone="tone"
              class="panel"
            >
              <ElIcon><component :is="icon" /></ElIcon>
              <div>
                <h2>{{ title }}</h2>
                <strong>{{ value }}</strong> {{ unit }}
                <p>{{ hint }}</p>
              </div>
            </article>
          </section></ReadState
        >
        <section class="panel flush">
          <div class="tabs">
            <button :aria-pressed="!issues" @click="home()">导入批次</button>
            <button :aria-pressed="issues" @click="home(true)">导入异常</button>
            <small v-if="data" class="push"
              >等待 {{ data.waiting_task_count }} · 处理中 {{ data.running_task_count }} 更新于
              {{ dateTime(data.updated_at) }}（北京）</small
            >
            <ElButton :icon="Refresh" aria-label="刷新概览和列表" @click="refresh" />
          </div>
          <IssueList v-if="issues" :refresh-key="revision" />
          <BatchList v-else :refresh-key="revision" @detail="showBatch" />
        </section>
      </div>
      <template v-if="file || batch">
        <div>
          <ElButton
            link
            :icon="ArrowLeft"
            @click="file && batch && !issues ? showBatch(batch) : home(issues)"
            >{{
              file && batch && !issues ? '返回批次详情' : issues ? '返回导入异常' : '返回导入批次'
            }}</ElButton
          >
        </div>
        <FileView
          v-if="file"
          :key="batch + '-' + file"
          :id="file"
          :batch="batch"
          @changed="refresh"
        />
        <BatchView v-else :key="batch" :id="batch" @changed="refresh" />
      </template>
    </div>
  </ElConfigProvider>
</template>
<style lang="scss" src="./ods.scss"></style>
