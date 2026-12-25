<script setup lang="ts">
import { onMounted, onUnmounted, ref, watchEffect } from 'vue'
import { ArrowUp } from 'lucide-vue-next'
import { useSky } from './store'
import { dateCN } from './time'
const sky = useSky()
const showTop = ref(false)
function updateTopButton() {
  showTop.value = window.scrollY >= Math.min(window.innerHeight, 640)
}
function backToTop() {
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  window.scrollTo({ top: 0, behavior: reduceMotion ? 'instant' : 'smooth' })
}
// Safari 的原生缩放手势独立于 Leaflet 使用的触摸事件。
function preventPageZoom(event: Event) {
  if (window.matchMedia('(pointer: coarse)').matches) event.preventDefault()
}
function syncClock() {
  sky.now = Date.now()
  const first = sky.events[0]
  if (!sky.busy && !sky.error && first && dateCN(sky.now) !== first.day) sky.load()
}
// 仅在最近场次结束或北京时间跨日时唤醒，无需轮询预报接口。
watchEffect((cleanup) => {
  const first = sky.events[sky.available[0]]
  if (!first) return
  const midnight = Date.parse(dateCN(sky.now) + 'T00:00:00+08:00') + 86400000
  const deadline = Math.min(Date.parse(first.end), midnight)
  const timer = window.setTimeout(syncClock, Math.max(0, deadline - Date.now()))
  cleanup(() => window.clearTimeout(timer))
})
onMounted(() => {
  updateTopButton()
  document.addEventListener('gesturestart', preventPageZoom, { passive: false })
  window.addEventListener('scroll', updateTopButton, { passive: true })
  window.addEventListener('resize', updateTopButton)
  sky.load()
  document.addEventListener('visibilitychange', syncClock)
})
onUnmounted(() => {
  document.removeEventListener('gesturestart', preventPageZoom)
  document.removeEventListener('visibilitychange', syncClock)
  window.removeEventListener('scroll', updateTopButton)
  window.removeEventListener('resize', updateTopButton)
})
</script>
<template>
  <main class="wrap">
    <div v-if="sky.error" role="alert" class="warning">
      {{ sky.error }} <button @click="sky.load()">重新加载</button>
    </div>
    <RouterView />
  </main>
  <footer v-if="sky.data || sky.error" class="wrap">
    气象数据 <a href="https://open-meteo.com/" target="_blank" rel="noopener">Open-Meteo</a> · GFS /
    ECMWF IFS ·
    <a href="https://ads.atmosphere.copernicus.eu/" target="_blank" rel="noopener">CAMS Global</a
    >（本站插值与评估）　｜　太阳位置 Astral　｜　北京时间 UTC+8
  </footer>
  <Transition name="back-top">
    <button v-if="showTop" class="back-top" aria-label="回到顶部" title="回到顶部" @click="backToTop">
      <ArrowUp :size="19" />
    </button>
  </Transition>
  <Transition name="toast"
    ><div class="toast" v-if="sky.notice" role="status">{{ sky.notice }}</div></Transition
  >
</template>
