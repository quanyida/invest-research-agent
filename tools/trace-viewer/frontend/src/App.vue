<template>
  <header class="masthead">
    <div class="masthead-inner">
      <router-link class="wordmark" to="/traces">
        <svg width="28" height="28" viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" rx="8" fill="currentColor"/><path d="M7 11h10M12 16h13M9 21h9" stroke="white" stroke-width="2" stroke-linecap="round"/></svg>
        Trace Desk
      </router-link>
      <span class="local-badge"><span></span>Windows 本地</span>
    </div>
  </header>
  <main class="shell"><router-view /></main>
</template>
