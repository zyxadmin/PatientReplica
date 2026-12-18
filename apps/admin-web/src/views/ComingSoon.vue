<template>
  <section class="upcoming" aria-labelledby="page-title">
    <h1 id="page-title">{{ $route.meta.title }}</h1>
    <div class="panel">
      <svg viewBox="0 0 96 80" fill="none" aria-hidden="true">
        <circle cx="48" cy="40" r="38" fill="var(--color-primary-soft)" />
        <g stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5">
          <rect x="19" y="18" width="57" height="42" rx="6" fill="var(--bg-surface)" />
          <path d="M19 30h57m-48-6h1m6 0h1m-7 16h19m-19 9h12" />
          <circle cx="66" cy="53" r="16" fill="var(--bg-surface)" />
          <path d="M66 44v9l6 4" />
        </g>
      </svg>
      <p>敬请期待</p>
    </div>
  </section>
</template>
<style scoped lang="scss">
.panel {
  margin-top: var(--section-gap);
  min-height: clamp(240px, 54vh, 560px);
  display: grid;
  place-content: center;
  justify-items: center;
  gap: 16px;
  color: var(--text-secondary);
  font-size: 16px;
}
svg {
  width: 96px;
  color: var(--color-action);
}
</style>
