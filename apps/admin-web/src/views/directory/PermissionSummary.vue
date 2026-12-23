<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElIcon } from 'element-plus'
import { Key, Check, Folder } from '@element-plus/icons-vue'
import { getTree, type PermissionMenu } from '@/api/directory'
import { useAdminRead } from '@/composables/useAdminRead'

const props = defineProps<{ codes: string[] }>()
const menus = ref<PermissionMenu[]>([])
const { run, loading, error } = useAdminRead('无法读取权限名称')
// 只补充详情中的名称。无法匹配时保留角色原始码，编辑仍独立读取并校验目录。
onMounted(() => {
  if (props.codes.length) void run(getTree, (data) => (menus.value = data))
})
const summary = computed(() => {
  const remaining = new Set(props.codes)
  const groups = menus.value.flatMap((menu) =>
    menu.children
      .map((group) => ({
        menu: menu.name,
        title: group.name,
        items: group.children.filter((item) => remaining.delete(item.code)),
      }))
      .filter((group) => group.items.length),
  )
  return { groups, remaining: [...remaining] }
})
</script>
<template>
  <section class="panel">
    <h3>
      <ElIcon><Key /></ElIcon>有效权限<small>{{ codes.length }} 项</small>
    </h3>
    <p v-if="!codes.length">暂无有效权限</p>
    <p v-else-if="loading" role="status">正在加载权限名称…</p>
    <p v-else-if="error">暂时无法读取权限名称，已显示权限码。请重新打开详情重试。</p>
    <div v-for="group in summary.groups" :key="group.items[0]?.code" class="group">
      <strong
        ><ElIcon><Folder /></ElIcon>{{ group.menu }} / {{ group.title }}</strong
      >
      <div class="chips">
        <span v-for="item in group.items" :key="item.code" class="chip checked"
          ><ElIcon><Check /></ElIcon>{{ item.name }}</span
        >
      </div>
    </div>
    <div v-if="!loading && summary.remaining.length" class="chips">
      <code v-for="code in summary.remaining" :key="code">{{ code }}</code>
    </div>
  </section>
</template>
<style scoped lang="scss">
small {
  margin-left: auto;
  color: var(--color-action);
}
p,
.group,
.chips {
  margin-top: 12px;
}
.group {
  padding: 14px;
  background: var(--bg-row-hover);
  border-radius: var(--radius-control);
}
strong,
.chips {
  display: flex;
  align-items: center;
  gap: 8px;
}
strong .el-icon {
  color: var(--color-action);
  font-size: 18px;
}
.chips {
  flex-wrap: wrap;
}
</style>
