<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, onBeforeUnmount, ref, shallowRef } from 'vue'
import type { Frame, Snapshot, Model } from '../api'
import { get } from '../api'
import { time } from '../time'
import { baseMap, type BaseMap } from '../maps/base'
import { field } from '../maps/region'
const MapInspector = defineAsyncComponent(() => import('./MapInspector.vue'))
const props = defineProps<{ snapshot: Snapshot; active: number; source: Model }>()
const viewport = ref<HTMLElement>()
const base = shallowRef<BaseMap>()
const region = shallowRef<Frame[]>()
const event = computed(() => props.snapshot.events[props.active])
const clouds = computed(() => region.value?.[props.active])
const geography = computed(() => clouds.value ?? props.snapshot.frames[props.active])
const values = computed(() => (clouds.value ? field(clouds.value, props.source, 'glow') : []))
const stamp = computed(() => clouds.value?.cloud_at)
const errors = ref({ base: '', cloud: '' })
const problem = computed(() => errors.value.base || errors.value.cloud)
const pending = new Set<string>()
async function load(key: 'base' | 'cloud') {
  if (pending.has(key) || { base: base.value, cloud: region.value }[key]) return
  pending.add(key)
  errors.value[key] = ''
  try {
    if (key === 'base') {
      const point = props.snapshot.frames[props.active]
      base.value = await baseMap(point?.location ?? point?.center ?? props.snapshot.grid)
    } else {
      region.value = await get<Frame[]>('/maps/' + props.snapshot.id + '/' + key)
    }
  } catch (e) {
    errors.value[key] = (e as Error).message
  } finally {
    pending.delete(key)
  }
}
const started = ref(false)
function start() {
  started.value = true
  observer?.disconnect()
  clearTimeout(timer)
  void load('base')
  void load('cloud')
}
let observer: IntersectionObserver | undefined
let timer: number
onMounted(() => {
  if (!('IntersectionObserver' in window)) {
    start()
    return
  }
  // 先展示本地底图。快速掠过或切换城市时，不请求整块区域预报。
  observer = new IntersectionObserver(
    ([entry]) => {
      clearTimeout(timer)
      if (!entry.isIntersecting) return
      void load('base')
      if (entry.intersectionRatio >= 0.55) timer = window.setTimeout(start, 650)
    },
    { threshold: [0, 0.55] },
  )
  observer.observe(viewport.value!)
})
onBeforeUnmount(() => {
  observer?.disconnect()
  clearTimeout(timer)
})
</script>
<template>
  <div class="forecast-atlas">
    <div ref="viewport" class="viewport" @click.once="start">
      <MapInspector
        v-if="geography && base"
        :base="base"
        :frame="geography"
        :event="event"
        :values="values"
        layer="glow"
        :source="source"
      />
      <div
        class="notice"
        v-if="problem || (started && !clouds) || (clouds && !values.some((v) => v != null))"
        role="status"
      >
        <template v-if="problem">{{ problem }} <button @click="start">重试</button></template>
        <template v-else-if="!clouds">正在加载火烧云预报…</template>
        <template v-else>该图层暂无预报</template>
      </div>
    </div>
    <div class="meta">
      <span>7 × 7 格点插值</span>
      <span v-if="stamp">区域云量 {{ time(stamp) }} 获取</span>
    </div>
  </div>
</template>
<style scoped>
.viewport {
  height: clamp(310px, 42svh, 430px);
  position: relative;
  display: grid;
  background: #182537;
  border-radius: 14px;
  overflow: hidden;
  isolation: isolate;
  margin: 14px 0 10px;
}
.notice {
  position: absolute;
  left: 50%;
  top: 50%;
  transform: translate(-50%, -50%);
  background: #111b2ce8;
  color: white;
  border-radius: 11px;
  padding: 10px 16px;
  text-align: center;
  font-size: 13px;
  width: max-content;
  max-width: 88%;
}
.notice button {
  color: #ffbf83;
  text-decoration: underline;
}
.meta {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: var(--muted);
}
@media (max-width: 780px) {
  .viewport {
    height: clamp(275px, 80vw, 370px);
    margin-inline: -7px;
  }
  .meta {
    font-size: 11px;
  }
}
</style>
