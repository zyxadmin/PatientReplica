<script setup lang="ts">
defineProps<{ words: string[] }>()
</script>
<template>
  <div class="preview" role="group" aria-label="实际外发词">
    <span>实际外发词</span>
    <ul v-if="words.length">
      <li v-for="(word, i) in words" :key="i">{{ word }}</li>
    </ul>
    <span v-else>尚未选择检索词</span>
  </div>
</template>
<style scoped lang="scss">
.preview,
ul {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.preview {
  font-size: 13px;
  color: var(--text-secondary);
}
ul {
  margin: 0;
  padding: 0;
  list-style: none;
  min-width: 0;
}
li {
  color: var(--color-action);
  background: var(--color-primary-soft);
  font-weight: 500;
  padding: 3px 9px;
  border-radius: 6px;
  overflow-wrap: anywhere;
  max-width: 100%;
}
</style>
