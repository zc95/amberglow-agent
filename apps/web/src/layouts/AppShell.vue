<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import ForecastPage from '../views/forecast/index.vue'
import { ArrowUp } from 'lucide-vue-next'

const showTop = ref(false)
/** 滚过一屏或 640 像素中较小的距离后显示返回按钮。 */
function updateTopButton() {
  showTop.value = window.scrollY >= Math.min(window.innerHeight, 640)
}
// 尊重系统的减少动态效果设置，避免强制播放长距离滚动动画。
function backToTop() {
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  window.scrollTo({ top: 0, behavior: reduceMotion ? 'instant' : 'smooth' })
}
// Safari 的原生缩放手势独立于 Leaflet 使用的触摸事件。
/**
 * 将触屏缩放交给地图，避免整页随之放大。
 * @param event 浏览器发出的手势开始事件
 */
function preventPageZoom(event: Event) {
  if (window.matchMedia('(pointer: coarse)').matches) event.preventDefault()
}
onMounted(() => {
  updateTopButton()
  document.addEventListener('gesturestart', preventPageZoom, { passive: false })
  window.addEventListener('scroll', updateTopButton, { passive: true })
  window.addEventListener('resize', updateTopButton)
})
onUnmounted(() => {
  document.removeEventListener('gesturestart', preventPageZoom)
  window.removeEventListener('scroll', updateTopButton)
  window.removeEventListener('resize', updateTopButton)
})
</script>

<template>
  <ForecastPage />
  <Transition name="back-top">
    <button v-if="showTop" class="back-top" aria-label="回到顶部" title="回到顶部" @click="backToTop">
      <ArrowUp :size="19" />
    </button>
  </Transition>
</template>
