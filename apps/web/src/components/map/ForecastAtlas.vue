<script setup lang="ts">
import { track } from '../../api/telemetry'
import { computed, defineAsyncComponent, onMounted, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useComparisonMap } from '../../composables/useComparisonMap'
import { LoaderCircle, X } from 'lucide-vue-next'
import type { BaseMap, Region, Snapshot, Model } from '../../api'
import { getMap } from '../../api'
import { localName } from '../../utils/placeIndex'
import { time } from '../../utils/time'
import { baseMap } from '../../utils/map/baseMap'
import { field } from '../../utils/map/regionGrid'
const MapInspector = defineAsyncComponent(() => import('./MapInspector.vue'))
const props = defineProps<{ snapshot: Snapshot; active: number; source: Model }>()
const { active: comparison, clear, focusPlace } = useComparisonMap()
const viewport = ref<HTMLElement>()
const base = shallowRef<BaseMap>()
const region = shallowRef<Region>()
const event = computed(() => props.snapshot.events[props.active])
const currentFrame = computed(() => region.value?.frames[props.active])
// 区域云量尚未返回时，先用快照里的网格定位，避免底图等待所有图层加载。
const geography = computed(() => currentFrame.value ?? props.snapshot.frames[props.active])
const values = computed(() => (currentFrame.value ? field(currentFrame.value, props.source) : []))
const stamp = computed(() => currentFrame.value?.cloud_at)
const errors = ref({ base: '', cloud: '' })
const problem = computed(() => errors.value.base || errors.value.cloud)
const loading = ref(false)
const retryIn = ref(0)
let retryTimer: number | undefined
let detailTimer: number | undefined
let observer: IntersectionObserver | undefined
let inViewport = false
let fetchingBase = false
const detailFailed = ref(false)
const fetchingDetails = ref(false)
const controller = new AbortController()

// 首次进入可视区时，底图与基础云量独立并发加载。
async function loadBase() {
  if (base.value || fetchingBase) return
  fetchingBase = true
  errors.value.base = ''
  try {
    const frame = props.snapshot.frames[0]
    base.value = await baseMap(frame.location ?? frame.center)
  } catch (e) {
    errors.value.base = (e as Error).message
  } finally {
    fetchingBase = false
  }
}

// 先用基础云量出图，停留一秒再按额度补充辅助天气。拖动和缩放不触发取数。
function scheduleDetails() {
  window.clearTimeout(detailTimer)
  if (
    !inViewport ||
    fetchingDetails.value ||
    retryIn.value ||
    !region.value?.preview ||
    detailFailed.value
  )
    return
  detailTimer = window.setTimeout(() => void loadDetails(), 1000)
}

async function loadDetails(canRetry = true) {
  if (!inViewport || fetchingDetails.value || retryIn.value || !region.value?.preview) return
  fetchingDetails.value = true
  detailFailed.value = false
  try {
    const result = await getMap(props.snapshot.id, controller.signal)
    if (result.preview) detailFailed.value = true
    else region.value = result
  } catch (e) {
    if (controller.signal.aborted) return
    detailFailed.value = true
    const { retryAfter = 0 } = e as Error & { retryAfter?: number }
    if (canRetry && retryAfter > 0 && retryAfter <= 60) scheduleRetry(retryAfter)
  } finally {
    fetchingDetails.value = false
  }
}

// 短期限流按服务端的等待时间重试一次。
function scheduleRetry(seconds: number) {
  const deadline = Date.now() + seconds * 1000
  retryIn.value = seconds
  retryTimer = window.setInterval(() => {
    retryIn.value = Math.max(0, Math.ceil((deadline - Date.now()) / 1000))
    if (retryIn.value > 0) return
    window.clearInterval(retryTimer)
    if (region.value?.preview) void loadDetails(false)
    else void loadCloud(false)
  }, 1000)
}

// 同一快照只加载一份城市网格，四个场次和两种模式共用。
async function loadCloud(canRetry = true) {
  if (!inViewport || loading.value || retryIn.value || region.value) return
  loading.value = true
  errors.value.cloud = ''
  try {
    region.value = await getMap(props.snapshot.id, controller.signal, true)
    scheduleDetails()
  } catch (e) {
    if (controller.signal.aborted) return
    const { message, retryAfter = 0 } = e as Error & { retryAfter?: number }
    errors.value.cloud = message
    if (canRetry && retryAfter > 0 && retryAfter <= 60) scheduleRetry(retryAfter)
  } finally {
    loading.value = false
  }
}

// 首次进入视口立即并发加载，滚动离开时取消尚未发出的补采。
let tracked = false
function start() {
  if (!tracked) {
    track('map')
    tracked = true
  }
  inViewport = true
  void loadBase()
  if (region.value) scheduleDetails()
  else void loadCloud()
}
// 只有从卡片发起定位时才滚动。地图内切换地点会复用同一组 places。
watch(
  () => comparison.value?.places,
  (next) => {
    if (!next || !viewport.value) return
    viewport.value.focus({ preventScroll: true })
    viewport.value.scrollIntoView({ block: 'center', behavior: 'instant' })
  },
  { flush: 'post' },
)
onMounted(() => {
  if (!('IntersectionObserver' in window)) return start()
  observer = new IntersectionObserver(([entry]) => {
    inViewport = entry.isIntersecting
    if (inViewport) start()
    else window.clearTimeout(detailTimer)
  })
  observer.observe(viewport.value!)
})
onBeforeUnmount(() => {
  controller.abort()
  window.clearTimeout(detailTimer)
  window.clearInterval(retryTimer)
  observer?.disconnect()
})
</script>
<template>
  <div class="forecast-atlas">
    <div ref="viewport" tabindex="-1" class="viewport" :aria-busy="loading">
      <MapInspector
        v-if="geography && base"
        :base="base"
        :frame="geography"
        :bands="snapshot.vividness_bands"
        :event="event"
        :values="values"
        :source="source"
      />
      <div
        class="notice"
        v-if="problem || loading || (currentFrame && !values.some((v) => v != null))"
        role="status"
      >
        <template v-if="retryIn && !errors.base">图层暂时限流，{{ retryIn }} 秒后更新</template>
        <template v-else-if="problem">{{ problem }} <button @click="start">重试</button></template>
        <template v-else-if="loading"
          ><LoaderCircle :size="15" aria-hidden="true" />正在加载火烧云预报…</template
        >
        <template v-else>该图层暂无预报</template>
      </div>
    </div>
    <div v-if="region?.preview" role="status" class="meta">
      <span v-if="retryIn">当前为基础预报，{{ retryIn }} 秒后重试补充图层</span>
      <template v-else-if="detailFailed"
        >补充图层暂不可用，已保留基础预报<button type="button" @click="loadDetails()">
          重试补充图层
        </button></template
      >
      <span v-else>基础预报已显示，正在补充图层…</span>
    </div>
    <div v-if="comparison" class="comparison-tools" role="group" aria-label="地图标注">
      <button :aria-pressed="!comparison.focus" @click="focusPlace()">全部</button>
      <button
        v-for="place in comparison.places"
        :key="place.key"
        :aria-pressed="comparison.focus === place.key"
        @click="focusPlace(place.key)"
      >
        {{ localName(place.key) }} {{ place.glow_index ?? '—' }}
        <small>{{ place.source }}</small>
      </button>
      <button class="clear" aria-label="清除地图标注" @click="clear">
        <X :size="16" /><span>清除</span>
      </button>
    </div>
    <div class="meta">
      <span>{{
        Object.keys(currentFrame?.places ?? {}).length
          ? '地名旁为当地预报，色带为插值估算'
          : '7 × 7 格点插值估算'
      }}</span>
      <span v-if="stamp">区域云量 {{ time(stamp) }} 获取</span>
    </div>
  </div>
</template>
<style scoped>
.meta button {
  color: inherit;
  text-decoration: underline;
  cursor: pointer;
}
.forecast-atlas {
  container-type: inline-size;
}
@container (max-width: 400px) {
  .comparison-tools .clear span {
    display: none;
  }
  .comparison-tools button {
    padding-inline: 5px;
  }
}
.comparison-tools {
  display: flex;
  gap: 5px;
  flex-wrap: wrap;
  align-items: stretch;
  margin-bottom: 10px;
}
.comparison-tools button {
  min-height: 40px;
  border: 1px solid var(--border);
  border-radius: var(--radius-control);
  padding: 5px clamp(4px, 1.5cqw, 8px);
  font-size: 13px;
  line-height: 1.4;
}
.comparison-tools button[aria-pressed='true'] {
  background: var(--accent-tint);
  border-color: #efc5ae;
  color: var(--accent-ink);
}
.comparison-tools small {
  display: block;
  font-size: 11px;
  color: var(--muted);
}
.comparison-tools .clear {
  display: flex;
  align-items: center;
  gap: 3px;
  margin-left: auto;
  border: 0;
  color: var(--muted);
}

.viewport {
  height: clamp(310px, 42svh, 430px);
  position: relative;
  display: grid;
  background: #182537;
  border-radius: var(--radius-inset);
  overflow: hidden;
  isolation: isolate;
  margin: 14px 0 10px;
}
.notice {
  position: absolute;
  display: flex;
  align-items: center;
  gap: 7px;
  z-index: 1;
  left: 50%;
  bottom: 36px;
  pointer-events: none;
  transform: translateX(-50%);
  background: #111b2ce8;
  color: white;
  border-radius: var(--radius-control);
  padding: 10px 16px;
  text-align: center;
  font-size: 13px;
  width: max-content;
  max-width: 88%;
}
.notice svg {
  animation: spin-map 0.9s linear infinite;
}
@keyframes spin-map {
  to {
    transform: rotate(360deg);
  }
}
@media (prefers-reduced-motion: reduce) {
  .notice svg {
    animation: none;
  }
}
.notice button {
  pointer-events: auto;
  color: #ffbf83;
  text-decoration: underline;
}
.meta {
  display: flex;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 4px;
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
