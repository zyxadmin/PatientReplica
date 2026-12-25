<script setup lang="ts">
import { ref } from 'vue'
import { ElDrawer, ElButton } from 'element-plus'
import 'element-plus/es/components/drawer/style/css'
import type { Article } from '@/api/literature'
defineProps<{ article: Article }>()
defineEmits<{ close: [] }>()
const open = ref(true)
const copied = ref('')
const identifiers = ['pmid', 'pmcid', 'doi'] as const
const precision = { day: '日', month: '月', year: '年', unknown: '未知' }
function availability(value: boolean | null) {
  return value === null ? '未知' : value ? '是' : '否'
}
async function copy(text: string) {
  try {
    await globalThis.navigator.clipboard.writeText(text)
    copied.value = '已复制标识'
  } catch {
    copied.value = '无法访问剪贴板，请选中标识手动复制'
  }
}
</script>
<template>
  <ElDrawer
    v-model="open"
    append-to-body
    title="文献详情"
    size="min(660px, 100vw)"
    header-class="article-head"
    @closed="$emit('close')"
  >
    <template #header><h2>文献详情</h2></template>
    <article>
      <h2>{{ article.title || '标题未提供' }}</h2>
      <h3>摘要</h3>
      <p class="abstract">{{ article.abstract || '未提供' }}</p>
      <h3>作者及出版信息</h3>
      <dl>
        <dt>作者</dt>
        <dd>{{ article.authors || '未提供' }}</dd>
        <dt>期刊</dt>
        <dd>{{ article.journal || '未提供' }}</dd>
        <dt>出版机构</dt>
        <dd>{{ article.publisher || '未提供' }}</dd>
        <dt>发表日期</dt>
        <dd>
          {{ article.publication_date || '未提供' }} · 精度{{ precision[article.date_precision] }}
        </dd>
        <dt>语言</dt>
        <dd>{{ article.language || '未提供' }}</dd>
        <dt>文献类型</dt>
        <dd>{{ article.publication_types.join(' / ') || '未提供' }}</dd>
      </dl>
      <h3>标识与出处</h3>
      <dl>
        <dt>平台</dt>
        <dd>Europe PMC · {{ article.host }} · v{{ article.source_version }}</dd>
        <dt>来源与编号</dt>
        <dd>
          {{ article.source || '未提供' }} · {{ article.id || '未提供' }}
          <ElButton v-if="article.id" link type="primary" @click="copy(article.id)"
            >复制编号</ElButton
          >
        </dd>
        <template v-for="key of identifiers" :key="key">
          <dt>{{ key.toUpperCase() }}</dt>
          <dd>
            {{ article[key] || '未提供' }}
            <ElButton v-if="article[key]" link type="primary" @click="copy(article[key])"
              >复制 {{ key.toUpperCase() }}</ElButton
            >
          </dd>
        </template>
      </dl>
      <p v-if="copied" role="status">{{ copied }}</p>
      <p v-if="article.missing_identifier" class="warning">标识缺失，无法追溯原始出处</p>
      <a
        v-else-if="article.landing_url"
        :href="article.landing_url"
        rel="noopener noreferrer"
        target="_blank"
        >原始出处</a
      >
      <p v-else>暂无已核实的出处链接</p>
      <h3>授权和状态</h3>
      <dl>
        <dt>开放获取</dt>
        <dd>{{ availability(article.open_access) }}</dd>
        <dt>站内全文</dt>
        <dd>{{ availability(article.in_epmc) }}</dd>
        <dt>原始许可</dt>
        <dd>{{ article.license || '未提供' }}</dd>
        <dt>商用审核</dt>
        <dd class="warning">未核实</dd>
        <dt>撤稿状态</dt>
        <dd>{{ article.retraction_status === 'unknown' ? '未知' : '未发现撤稿标记' }}</dd>
      </dl>
    </article>
  </ElDrawer>
</template>
<style scoped lang="scss">
:global(.article-head.el-drawer__header) {
  margin: 0;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--border-default);
}
article {
  overflow-wrap: anywhere;
}
.abstract {
  white-space: pre-wrap;
  line-height: 1.75;
}
h3 {
  font-size: 15px;
  color: var(--text-primary);
  margin: 20px 0 10px;
}
dl {
  display: grid;
  grid-template-columns: 76px minmax(0, 1fr);
  gap: 10px;
  margin: 0 0 12px;
}
dd {
  margin: 0;
}
dt {
  color: var(--text-secondary);
}
.warning {
  color: var(--status-warning-text);
}
</style>
