<script setup lang="ts">
defineProps<{ disabled?: boolean; self?: boolean; wasAdmin?: boolean }>()
const admin = defineModel<boolean>({ required: true })
</script>
<template>
  <div class="admin-identity">
    <label><input v-model="admin" type="checkbox" :disabled="disabled || self" />设为管理员</label>
    <p v-if="self">不能撤销自己的管理员身份。</p>
    <p v-else-if="admin">管理员可管理全部账号，并访问所有业务模块和操作日志。</p>
    <p v-else-if="wasAdmin">保存后将撤销管理员身份，账号仅保留已获授权的业务权限。</p>
    <p v-else>普通账号只能访问已获授权的业务模块。</p>
  </div>
</template>
<style scoped lang="scss">
.admin-identity {
  label {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    font-weight: 500;
    cursor: pointer;
  }
  input {
    margin: 0;
    width: 16px;
    height: 16px;
    accent-color: var(--color-primary);
  }
  label:has(:disabled) {
    cursor: not-allowed;
  }
  p {
    margin: 4px 0 0 24px;
    color: var(--text-secondary);
    font-size: 13px;
    line-height: 1.5;
  }
}
</style>
