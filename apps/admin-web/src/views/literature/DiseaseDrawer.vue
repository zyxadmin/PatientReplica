<script setup lang="ts">
import { ref, watch, nextTick } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { ElButton, ElDrawer, ElInput } from 'element-plus'
import 'element-plus/es/components/drawer/style/css'
import SystemActionButton from '@/components/common/SystemActionButton.vue'
import { useAuthStore } from '@/stores/useAuthStore'
import { useDiseases } from './useDiseases'
import WordPreview from './WordPreview.vue'
import { preview } from './filters'
const emit = defineEmits<{ refresh: []; close: [] }>()
const auth = useAuthStore()
const {
  page,
  total,
  rows,
  busy,
  readFailed,
  notice,
  pending,
  editing,
  draft,
  original,
  confirming,
  latest,
  issue,
  dirty,
  locked,
  canSave,
  edit,
  clear,
  load,
  retry,
  save,
  toggle,
} = useDiseases(() => emit('refresh'))
const visible = ref(true)
const discard = ref<'close' | 'list'>()
const area = ref<globalThis.HTMLElement>()
function focus(selector: string) {
  void nextTick(() => area.value?.querySelector<globalThis.HTMLElement>(selector)?.focus())
}
watch(editing, (value) => focus(value ? 'input' : '.add'))
watch(confirming, (row) => {
  if (row) focus('.confirm')
})
watch(notice, (value) => {
  if (value) focus('.notice')
})
function resume() {
  discard.value = undefined
  focus(locked.value ? '.notice' : 'input')
}
function leave(target: 'close' | 'list') {
  if (busy.value) return
  if (dirty.value && auth.canManageDiseases) {
    discard.value = target
    focus('.continue')
  } else exit(target)
}
function exit(target: 'close' | 'list') {
  discard.value = undefined
  if (target === 'close') {
    if (pending.value) emit('refresh')
    visible.value = false
  } else clear()
}
onBeforeRouteLeave(
  () =>
    !auth.user ||
    !auth.canManageDiseases ||
    !visible.value ||
    (!busy.value && (!dirty.value || globalThis.confirm('放弃未保存的病种修改并离开？'))),
)
</script>
<template>
  <ElDrawer
    v-model="visible"
    title="病种管理"
    size="min(650px,100vw)"
    append-to-body
    body-class="disease-body"
    header-class="disease-header"
    :show-close="!busy && !discard"
    :close-on-click-modal="false"
    :close-on-press-escape="!busy && !discard"
    :before-close="() => leave('close')"
    @closed="emit('close')"
  >
    <template #header><h2>病种管理</h2></template>
    <div ref="area" class="content">
      <div v-if="discard" class="panel prompt">
        <strong>放弃尚未保存的修改？</strong>
        <div class="buttons">
          <ElButton class="continue" @click="resume">继续编辑</ElButton>
          <ElButton type="danger" plain @click="exit(discard)">放弃修改</ElButton>
        </div>
      </div>
      <div
        v-if="notice"
        class="panel notice"
        :role="notice === '已保存病种' ? 'status' : 'alert'"
        tabindex="-1"
      >
        {{ notice }}
        <ElButton v-if="pending" :disabled="busy" @click="retry">重新核对</ElButton>
        <ElButton v-else-if="readFailed" :disabled="busy" @click="load(page)">重试</ElButton>
        <div v-if="latest">
          最新记录 · v{{ latest.version }} · {{ latest.enabled ? '已启用' : '已停用' }}
          <p>{{ latest.name_zh }} · {{ latest.name_en || '英文名未提供' }}</p>
          <p>
            别名 ·
            {{ [...(latest.aliases.zh ?? []), ...(latest.aliases.en ?? [])].join('、') || '无' }}
          </p>
          <p>检索词 · {{ latest.keywords.join('、') }}</p>
          <ElButton v-if="editing" @click="edit(latest)">使用最新记录</ElButton>
        </div>
      </div>
      <form v-if="editing" autocomplete="off" @submit.prevent="!discard && save()">
        <section class="panel">
          <h3>{{ original ? '编辑病种 · v' + original.version : '新增病种' }}</h3>
          <div class="fields">
            <div>
              <label for="dz">中文名</label
              ><ElInput
                id="dz"
                v-model="draft.zh"
                :disabled="busy || locked || !!discard"
                placeholder="必填"
              />
            </div>
            <div>
              <label for="de">英文名</label
              ><ElInput
                id="de"
                v-model="draft.en"
                :disabled="busy || locked || !!discard"
                placeholder="选填"
              />
            </div>
            <div>
              <label for="daz">中文别名</label
              ><ElInput
                id="daz"
                v-model="draft.aliasesZh"
                type="textarea"
                :disabled="busy || locked || !!discard"
                placeholder="每行一个简称或别名"
              />
            </div>
            <div>
              <label for="dae">英文别名</label
              ><ElInput
                id="dae"
                v-model="draft.aliasesEn"
                type="textarea"
                :disabled="busy || locked || !!discard"
                placeholder="每行一个简称或别名"
              />
            </div>
          </div>
        </section>
        <section class="panel">
          <label for="dk">检索词</label
          ><ElInput
            id="dk"
            v-model="draft.keywords"
            type="textarea"
            :rows="4"
            :disabled="busy || locked || !!discard"
            placeholder="必填，每行一个公开医学短语"
          />
          <p>仅检索词用于外部查询。最多 20 条，每条最多 80 字。请勿录入患者信息或业务资料。</p>
          <WordPreview :words="preview(draft.keywords, 20)" />
          <p v-if="issue" class="problem" role="alert">{{ issue }}</p>
        </section>
        <div class="buttons">
          <ElButton :disabled="busy || !!discard || !!pending" @click="leave('list')"
            >返回列表</ElButton
          >
          <ElButton
            type="primary"
            native-type="submit"
            :disabled="!canSave || !!discard"
            :loading="busy"
            >保存</ElButton
          >
        </div>
      </form>
      <section v-else class="panel">
        <div class="bar">
          <h3>病种列表 · {{ total }}</h3>
          <ElButton
            type="primary"
            class="add"
            :disabled="busy || locked || !!confirming || readFailed"
            @click="edit()"
            >新增病种</ElButton
          >
        </div>
        <div v-if="confirming" class="prompt">
          <p>
            确认{{ confirming.enabled ? '停用' : '启用' }}“{{ confirming.name_zh }}”？{{
              confirming.enabled ? '停用后将不能选择此病种进行检索。' : '启用后将可在检索页选择。'
            }}
          </p>
          <div class="buttons">
            <ElButton :disabled="busy" @click="confirming = undefined">取消</ElButton>
            <ElButton
              class="confirm"
              :type="confirming.enabled ? 'danger' : 'primary'"
              :loading="busy"
              @click="toggle"
              >{{ confirming.enabled ? '确认停用' : '确认启用' }}</ElButton
            >
          </div>
        </div>
        <p v-if="busy" role="status">正在处理…</p>
        <table v-if="rows.length && !readFailed" aria-label="病种列表">
          <thead>
            <tr>
              <th>名称与检索词</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in rows" :key="row.id">
              <td>
                <strong>{{ row.name_zh }}</strong>
                <span :class="{ inactive: !row.enabled }">{{
                  row.enabled ? '已启用' : '已停用'
                }}</span>
                <p v-if="row.name_en">{{ row.name_en }}</p>
                <p>{{ row.keywords.join(' · ') }}</p>
              </td>
              <td>
                <div class="buttons">
                  <SystemActionButton
                    action="编辑"
                    :disabled="busy || locked || !!confirming"
                    @click="edit(row)"
                  />
                  <SystemActionButton
                    :action="row.enabled ? '停用' : '启用'"
                    :disabled="busy || locked || !!confirming"
                    @click="confirming = row"
                  />
                </div>
              </td>
            </tr>
          </tbody>
        </table>
        <p v-else-if="!busy && !readFailed">暂无病种</p>
        <div class="buttons">
          <ElButton :disabled="busy || locked || page <= 1 || !!confirming" @click="load(page - 1)"
            >上一页</ElButton
          >
          <span>{{ page }} / {{ Math.max(1, Math.ceil(total / 20)) }}</span>
          <ElButton
            :disabled="busy || locked || page * 20 >= total || !!confirming"
            @click="load(page + 1)"
            >下一页</ElButton
          >
        </div>
      </section>
    </div>
  </ElDrawer>
</template>
<style scoped lang="scss">
:global(.el-drawer__header.disease-header) {
  margin-bottom: 0;
  padding-bottom: 16px;
}
:global(.el-drawer__body.disease-body) {
  background: var(--bg-canvas);
  padding: 16px;
}
.content,
form,
.panel,
.prompt {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  overflow-wrap: anywhere;
}
.panel {
  gap: 12px;
}
.fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}
h3 {
  font-size: 15px;
  color: var(--text-primary);
  margin: 0;
}
label {
  display: block;
  margin-bottom: 6px;
}
p,
label,
span {
  font-size: 13px;
  color: var(--text-secondary);
}
.bar,
.buttons {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  justify-content: space-between;
}
.buttons {
  justify-content: flex-end;
}
.buttons .el-button {
  margin: 0;
}
.prompt,
.notice {
  padding: 12px;
  background: var(--status-warning-bg);
  color: var(--status-warning-text);
  border-radius: var(--radius-control);
}
.notice[role='status'] {
  color: var(--status-success-text);
  background: var(--status-success-bg);
}
.problem,
.inactive {
  color: var(--status-danger-text);
}
table {
  border-collapse: collapse;
  table-layout: fixed;
  width: 100%;
  text-align: left;
}
th,
td {
  border-bottom: 1px solid var(--border-default);
  padding: 10px 4px;
}
th {
  background: var(--bg-subtle);
  font-weight: 500;
}
th:last-child,
td:last-child {
  width: 150px;
  text-align: right;
}
@media (max-width: 540px) {
  .fields {
    grid-template-columns: minmax(0, 1fr);
  }
  th:last-child,
  td:last-child {
    width: 80px;
  }
  .panel {
    padding: 12px;
  }
}
</style>
