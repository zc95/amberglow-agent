<script setup lang="ts">
import ForecastContent from '../../components/forecast/ForecastContent.vue'
import { usePlaces } from '../../composables/usePlaces'

// v-if 会推迟子组件的 setup，确保两个 store 首次读取本地记录时已有完整的地点索引。
const { state, start } = usePlaces()
</script>

<template>
  <ForecastContent v-if="state === 'ready'" />
  <main v-else class="wrap">
    <div v-if="state === 'error'" role="alert" class="warning">
      城市目录加载失败，请检查网络。<button @click="start">重新加载</button>
    </div>
    <p v-else role="status" class="muted loading">正在加载城市目录…</p>
  </main>
</template>
<style scoped>
.loading {
  text-align: center;
  padding: 32px;
  animation: reveal 150ms 350ms backwards;
}
@keyframes reveal {
  from {
    opacity: 0;
  }
  to {
    opacity: 1;
  }
}
</style>
