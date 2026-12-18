<script setup lang="ts">
import { onMounted, useTemplateRef } from 'vue'
import { ElButton } from 'element-plus'
defineEmits<{ proceed: [] }>()
const dialog = useTemplateRef('dialog')
onMounted(() => dialog.value?.showModal())
</script>
<template>
  <dialog
    ref="dialog"
    class="app-dialog is-expired"
    role="alertdialog"
    aria-labelledby="expired-title"
    aria-describedby="expired-detail"
    @cancel.prevent
  >
    <header class="el-dialog__header"><h2 id="expired-title">登录已失效</h2></header>
    <div class="el-dialog__body">
      <svg
        width="56"
        height="56"
        viewBox="0 0 56 56"
        aria-hidden="true"
        fill="none"
        stroke="currentColor"
        stroke-linecap="round"
        stroke-linejoin="round"
        stroke-width="2.2"
      >
        <circle cx="28" cy="28" r="28" fill="var(--status-warning-bg)" stroke="none" />
        <path d="M40 23v-6L27 12l-13 5v10c0 8 7 14 13 17l3-2" />
        <circle cx="37" cy="33" r="9" />
        <path d="M37 28v5l3 2" />
      </svg>
      <p id="expired-detail">当前会话已结束，请重新登录后继续操作。</p>
    </div>
    <footer class="el-dialog__footer">
      <ElButton type="primary" autofocus @click="$emit('proceed')">重新登录</ElButton>
    </footer>
  </dialog>
</template>
<style scoped lang="scss">
dialog.app-dialog {
  width: 400px;
  margin: auto;
  &:not([open]) {
    display: none;
  }
  .el-dialog__body {
    text-align: center;
  }
  svg {
    color: var(--status-warning-dot);
    margin-bottom: 12px;
  }
}
</style>
