<script setup lang="ts">
import { onBeforeUnmount, onMounted, onUpdated, ref } from 'vue'

// 选中状态由按钮的 aria-pressed 决定。滑块只负责视觉反馈，不触发业务切换。
const group = ref<HTMLElement>()
const indicator = ref<HTMLElement>()
let previous: HTMLElement | null = null
let observer: ResizeObserver | undefined

// 使用实际位置和宽度，兼容不等宽的模式名、居中的场次和不同屏宽。
function align() {
  const root = group.value
  const slider = indicator.value
  if (!root || !slider) return
  const active = root.querySelector<HTMLElement>('button[aria-pressed="true"]')
  slider.hidden = !active
  if (!active) {
    previous = null
    return
  }

  // 首屏、布局变化和旧场次被移除时直接就位。快速连点由 CSS 从当前位置接续。
  const animate = active !== previous && root.contains(previous)
  previous = active
  const box = active.getBoundingClientRect()
  const parent = root.getBoundingClientRect()
  slider.style.transitionDuration = animate ? '' : '0s'
  slider.style.transform = `translateX(${box.left - parent.left}px)`
  slider.style.top = `${box.top - parent.top}px`
  slider.style.width = `${box.width}px`
  slider.style.height = `${box.height}px`
}

// 按钮被替换或场次数量变化时，容器宽度可能不变，需要同时跟踪 Vue 更新。
onUpdated(align)
onMounted(() => {
  align()
  observer = new ResizeObserver(align)
  observer.observe(group.value!)
})
onBeforeUnmount(() => observer?.disconnect())
</script>

<template>
  <div ref="group" class="sliding-group" role="group">
    <i ref="indicator" class="indicator" aria-hidden="true"></i>
    <slot />
  </div>
</template>

<style scoped>
.sliding-group {
  position: relative;
  isolation: isolate;
}
.indicator {
  position: absolute;
  left: 0;
  z-index: -1;
  pointer-events: none;
  border-radius: var(--indicator-radius, var(--radius-control));
  background: var(--indicator-color);
  box-shadow: var(--indicator-shadow);
  transition-property: transform, width;
  transition-duration: var(--indicator-duration);
  /* 起步留出可见的滑动过程，接近目标时平缓减速。 */
  transition-timing-function: cubic-bezier(0.3, 0.12, 0.25, 1);
}
@media (prefers-reduced-motion: reduce) {
  .indicator {
    transition: none;
  }
}
</style>
