<script setup lang="ts">
import { ref, shallowRef, nextTick, watch } from 'vue'
import { ElButton, ElSelect, ElOption } from 'element-plus'
import { formatTime } from '@/utils/localTime'
import SystemActionButton from '@/components/common/SystemActionButton.vue'
import type { Article, Count, Results, Size, Source } from '@/api/literature'
import ArticleDrawer from './ArticleDrawer.vue'
const props = defineProps<{
  total: Count
  source: Source
  summary: string
  page?: Results
  position: number
  size: Size
  loop: boolean
  restart: boolean
  changed: string
  hasNext: boolean
  busy?: string
  blocked: boolean
}>()
const emit = defineEmits<{ list: [index?: number, size?: Size]; count: [] }>()
const article = shallowRef<Article>()
const expanded = ref(false)
const hasOpenedList = ref(!!props.page)
let trigger: globalThis.HTMLElement | null
function open(row: Article) {
  trigger =
    globalThis.document.activeElement instanceof globalThis.HTMLElement
      ? globalThis.document.activeElement
      : null
  article.value = row
}
async function close() {
  article.value = undefined
  await nextTick()
  if (globalThis.document.activeElement === globalThis.document.body) trigger?.focus()
  trigger = null
}
watch(
  () => props.page,
  (current) => {
    if (current) hasOpenedList.value = true
    article.value = undefined
  },
)
</script>
<template>
  <section class="panel results" aria-label="检索结果">
    <header>
      <div>
        <h2>
          {{ source.name }} · 命中 <b>{{ total.hit_count }}</b> 条
        </h2>
        <p>
          {{ total.host }} · <time>{{ formatTime(total.queried_at) }}</time>
        </p>
      </div>
      <div class="tools">
        <ElButton :aria-expanded="expanded" @click="expanded = !expanded">查看检索式</ElButton>
        <ElButton v-if="restart" :disabled="blocked" @click="emit('list')">从首页重查</ElButton>
        <ElButton
          v-else-if="!page && total.hit_count"
          type="primary"
          :disabled="blocked"
          :loading="busy === 'list'"
          @click="emit('list')"
          >查看列表</ElButton
        >
      </div>
    </header>
    <p>{{ summary }}</p>
    <pre v-if="expanded" role="textbox" aria-label="检索式" aria-readonly="true" tabindex="0">{{
      total.effective_query
    }}</pre>
    <div v-if="loop || changed" class="updates">
      <p v-if="changed" role="status">{{ changed }}，来源结果可能变化。</p>
      <p v-if="loop" role="alert">来源返回重复的分页凭据，已停止翻页。</p>
      <ElButton :disabled="blocked" @click="emit('count')">重新查询</ElButton>
    </div>
    <template v-if="page">
      <table aria-label="文献列表" :aria-busy="!!busy">
        <thead>
          <tr>
            <th>标题与来源</th>
            <th>出版信息</th>
            <th>许可与状态</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(row, i) in page.items" :key="i">
            <td>
              <strong>{{ row.title || '标题未提供' }}</strong>
              <p class="authors">
                {{ row.authors || '作者未提供' }} · {{ row.journal || '期刊未提供' }}
              </p>
              <p>{{ row.source || '来源未提供' }} · {{ row.id || '标识缺失' }}</p>
            </td>
            <td>
              {{ row.publication_date || '日期未提供' }} · {{ row.language || '语言未提供' }}
              <p>{{ row.publication_types.join(' / ') || '类型未提供' }}</p>
            </td>
            <td>
              {{ row.license || '许可未提供' }} · <span>商用未核实</span>
              <p>{{ row.retraction_status === 'unknown' ? '撤稿状态未知' : '未发现撤稿标记' }}</p>
            </td>
            <td><SystemActionButton action="详情" :disabled="!!busy" @click="open(row)" /></td>
          </tr>
        </tbody>
      </table>
      <p v-if="!page.items.length">本页暂无文献</p>
    </template>
    <footer v-if="hasOpenedList && !restart">
      <ElSelect
        :model-value="size"
        aria-label="每页条数"
        filterable
        :disabled="blocked"
        @change="(value) => emit('list', 0, value)"
      >
        <ElOption
          v-for="n in source.capabilities.page_sizes"
          :key="n"
          :label="n + ' 条/页'"
          :value="n"
        />
      </ElSelect>
      <div v-if="page" class="tools">
        <ElButton :disabled="blocked || position === 0" @click="emit('list', position - 1)"
          >上一页</ElButton
        >
        <span>第 {{ position + 1 }} 页</span>
        <ElButton :disabled="blocked || !hasNext" @click="emit('list', position + 1)"
          >下一页</ElButton
        >
      </div>
    </footer>
    <ArticleDrawer v-if="article" :article="article" @close="close" />
  </section>
</template>
<style scoped lang="scss">
.results {
  min-width: 0;
  overflow-wrap: anywhere;
}
header,
footer,
.tools,
.updates {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
header,
footer {
  justify-content: space-between;
}
header {
  margin-bottom: 8px;
}
b {
  font-size: 22px;
  color: var(--color-action);
}
p {
  font-size: 13px;
  color: var(--text-secondary);
  margin: 4px 0;
}
.tools .el-button {
  margin: 0;
}
pre {
  padding: 12px;
  background: var(--bg-subtle);
  border-radius: var(--radius-control);
  white-space: pre-wrap;
  max-height: 160px;
  overflow: auto;
  font: 13px/1.6 var(--font-mono);
}
table {
  width: 100%;
  table-layout: fixed;
  border-collapse: collapse;
  margin-block: 16px;
  text-align: left;
}
th,
td {
  padding: 12px;
  border-bottom: 1px solid var(--border-default);
}
th {
  background: var(--bg-subtle);
  font-size: 13px;
  font-weight: 500;
}
th:nth-child(2),
th:nth-child(3) {
  width: 22%;
}
th:last-child,
td:last-child {
  text-align: right;
  width: 88px;
}
strong {
  color: var(--text-primary);
  font-weight: 600;
}
.authors {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  overflow: hidden;
}
.updates p,
td span {
  color: var(--status-warning-text);
}
footer .el-select {
  width: 116px;
}
@media (max-width: 990px) {
  thead {
    display: none;
  }
  table,
  tbody,
  tr,
  td {
    display: block;
  }
  tr {
    border-top: 1px solid var(--border-default);
    padding: 12px 0;
    display: grid;
    gap: 6px;
    grid-template-columns: minmax(0, 1fr) auto;
  }
  td {
    padding: 0;
    border: none;
    font-size: 13px;
    grid-column: 1/-1;
  }
  td:first-child {
    font-size: 14px;
  }
  td:nth-child(3) {
    grid-column: 1;
  }
  td:last-child {
    grid-column: 2;
    align-self: center;
    width: auto;
  }
  .tools {
    gap: 6px;
  }
}
</style>
