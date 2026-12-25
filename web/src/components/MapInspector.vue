<script setup lang="ts">
import { ref, computed, onBeforeUnmount, onMounted, watch } from 'vue'
import { Plus, Minus, LocateFixed, Layers, Compass, X } from 'lucide-vue-next'
import { getPosition, getTimes } from 'suncalc'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import type { Frame, Field, Forecast, Model } from '../api'
import type { BaseMap } from '../maps/base'
import { texture, terrain, towns, landmarks, palette } from '../maps/draw'
import { read, type Geo, type Overlay } from '../maps/region'
import { formatVividness } from '../advice'
import { time } from '../time'

const props = defineProps<{
  base: BaseMap
  frame: Frame
  event: Forecast
  values: Field
  layer: Overlay
  source: Model
}>()
const host = ref<HTMLElement>(),
  land = ref<HTMLCanvasElement>(),
  ruler = ref<HTMLCanvasElement>(),
  sky = ref<HTMLCanvasElement>()
const zoom = ref(0),
  homeZoom = ref(0),
  point = ref<Geo>(),
  visible = ref(true)
const street = ref(false),
  failed = ref(false)
const origin = props.frame.location ?? props.frame.center
const [lat, lon] = props.frame.center
const bounds = L.latLngBounds([lat - 1.5, lon - 1.75], [lat + 1.5, lon + 1.75])
const nearby = towns(props.event.city, origin)
const localGlow = computed(() =>
  props.layer === 'glow' ? props.event.outlooks[props.source].vividness_index : null,
)
const legend = computed(() =>
  props.layer === 'glow'
    ? ['很低', '微烧', '小烧', '小到中', '中烧', '中到大', '大烧']
    : props.layer === 'aod'
      ? ['0', '0.5', '1.0+']
      : ['0%', '50%', '100%'],
)
const stamp = computed(
  () => props.event.day.slice(5).replace('-', '/') + ' ' + time(props.event.valid_at),
)
let map: L.Map,
  observer: ResizeObserver,
  pending = 0
let image: HTMLCanvasElement
function schedule() {
  if (!pending)
    pending = requestAnimationFrame(() => {
      pending = 0
      paint()
    })
}
function context(el: HTMLCanvasElement, w: number, h: number) {
  const dpr = Math.min(3, window.devicePixelRatio || 1)
  if (el.width !== Math.round(w * dpr) || el.height !== Math.round(h * dpr)) {
    el.width = Math.round(w * dpr)
    el.height = Math.round(h * dpr)
  }
  const ctx = el.getContext('2d')!
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.clearRect(0, 0, w, h)
  return ctx
}
function paint() {
  if (!land.value || !sky.value || !zoom.value) return
  const { x: w, y: h } = map.getSize()
  const offset = map.layerPointToContainerPoint(L.point(0, 0)).subtract(map.getPixelOrigin())
  const project = (p: Geo) => map.project(p).add(offset)
  const ctx = context(sky.value, w, h)
  const background = context(land.value, w, h)
  terrain(background, props.base, project, w, h)
  const nw = map.latLngToContainerPoint(bounds.getNorthWest())
  const se = map.latLngToContainerPoint(bounds.getSouthEast())
  if (visible.value && props.values.length) {
    ctx.globalAlpha = street.value ? 0.5 : 0.88
    ctx.drawImage(image, nw.x, nw.y, se.x - nw.x, se.y - nw.y)
    ctx.globalAlpha = 1
    ctx.strokeStyle = '#d7e9fa55'
    ctx.setLineDash([4, 4])
    ctx.strokeRect(nw.x, nw.y, se.x - nw.x, se.y - nw.y)
    ctx.setLineDash([])
  }
  paintRuler()
}
const sun = computed(() => (props.event.period === 'morning' ? '日出' : '日落'))
const bearing = computed(() => {
  if (!point.value) return props.event.bearing
  const [lat, lon] = point.value
  const day = new Date(props.event.day + 'T12:00:00+08:00')
  const times = getTimes(day, lat, lon, 0, 480)
  const at = props.event.period === 'morning' ? times.sunrise : times.sunset
  return at ? (Math.round(getPosition(at, lat, lon).azimuth * 10) / 10) % 360 : null
})
let animation = 0
let progress = 1
// 动画仅更新标尺层，底图和预报纹理不随每帧重绘。
function paintRuler() {
  if (!ruler.value || !zoom.value) return
  const { x: w, y: h } = map.getSize()
  const offset = map.layerPointToContainerPoint(L.point(0, 0)).subtract(map.getPixelOrigin())
  landmarks(
    context(ruler.value, w, h),
    (p) => map.project(p).add(offset),
    w,
    h,
    point.value ? '机位' : props.event.city,
    street.value && !failed.value ? [] : nearby,
    point.value ?? origin,
    bearing.value,
    sun.value,
    zoom.value,
    progress,
  )
}
function unfold() {
  cancelAnimationFrame(animation)
  const start = performance.now()
  const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches
  function frame(now: number) {
    const t = reduced ? 1 : Math.min(1, Math.max(0, now - start) / 580)
    progress = 1 - (1 - t) ** 2
    paintRuler()
    if (t < 1) animation = requestAnimationFrame(frame)
  }
  frame(start)
}
const outside = ref(false)
let hintTimer: number
function select(p: Geo | undefined) {
  clearTimeout(hintTimer)
  outside.value = !!p && !bounds.contains(p)
  if (outside.value) {
    hintTimer = window.setTimeout(() => {
      outside.value = false
    }, 1800)
    return false
  }
  point.value = p
  if (p) {
    // 给边缘机位留出标尺空间，避免方向线刚起笔就离开可视区。
    const { x, y } = map.getSize()
    map.panInside(p, { padding: [Math.min(120, x * 0.26), Math.min(115, y * 0.4)], animate: false })
  }
  return true
}
const reading = computed(() => {
  const p = point.value
  if (!p || !visible.value) return ''
  const value = read(props.frame, props.values, p, localGlow.value)
  const result = !Number.isFinite(value)
    ? '暂无数据'
    : props.layer === 'glow'
      ? '火烧云鲜艳度 ' + formatVividness(value)
      : props.layer === 'aod'
        ? 'AOD ' + value.toFixed(2)
        : '云量 ' + Math.round(value) + '%'
  return p[0].toFixed(3) + '°N · ' + p[1].toFixed(3) + '°E　' + result
})
function move(dx: number, dy: number) {
  const p = point.value ?? origin
  const next = map.containerPointToLatLng(map.latLngToContainerPoint(p).add([dx * 32, dy * 32]))
  select([next.lat, next.lng])
}
function wheel(e: WheelEvent) {
  if (!e.ctrlKey && !e.metaKey) return
  e.preventDefault()
  const zoomDelta = Math.max(-1, Math.min(1, -e.deltaY / 60))
  map.setZoomAround(map.mouseEventToContainerPoint(e), map.getZoom() + zoomDelta)
}
function reset() {
  select(undefined)
  map.setView(origin, homeZoom.value, { animate: false })
}
function resize() {
  if (!host.value?.clientWidth || !host.value.clientHeight) return
  map.invalidateSize({ pan: true, animate: false })
  // 以格点范围适配首屏，用户手动缩放后不因抽屉高度变化而重置。
  const fit = map.getBoundsZoom(bounds, true)
  homeZoom.value = Math.min(8.5, fit + 0.25)
  map.setMinZoom(homeZoom.value - 1)
  if (!zoom.value) reset()
  schedule()
}
function redraw() {
  visible.value = true
  image = texture(props.frame, props.values, props.layer, localGlow.value)
  schedule()
}
watch(() => [props.values, props.layer, props.event, localGlow.value], redraw)
watch(visible, schedule)
watch([point, sun, () => props.event.day], unfold)
onMounted(() => {
  const touch = window.matchMedia('(pointer: coarse)').matches
  map = L.map(host.value!, {
    zoomControl: false,
    attributionControl: false,
    keyboard: false,
    // 手机单指滚动正文，双指平移缩放。桌面保留拖动，按住修饰键再滚轮缩放。
    dragging: !touch,
    doubleClickZoom: !touch,
    scrollWheelZoom: false,
    zoomAnimation: false,
    zoomSnap: 0.25,
    zoomDelta: 1,
    maxZoom: 16,
    maxBounds: bounds.pad(0.45),
    maxBoundsViscosity: 1,
  })
  const tiles = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
    referrerPolicy: 'origin',
    maxZoom: 16,
    updateWhenIdle: true,
    keepBuffer: 1,
    noWrap: true,
  })
  tiles.on('tileerror', () => {
    failed.value = true
  })
  map
    .on('move zoom', schedule)
    .on('zoomend', () => {
      zoom.value = map.getZoom()
      street.value = zoom.value >= 9
      if (!map.hasLayer(tiles)) {
        failed.value = false
        tiles.addTo(map)
      }
      tiles.setOpacity(street.value ? 1 : 0.5)
    })
    .on('click', (e: L.LeafletMouseEvent) => {
      const onOrigin = e.containerPoint.distanceTo(map.latLngToContainerPoint(origin)) <= 8
      if (select(onOrigin ? origin : [e.latlng.lat, e.latlng.lng])) visible.value = true
    })
  redraw()
  resize()
  observer = new ResizeObserver(resize)
  observer.observe(host.value!)
})
onBeforeUnmount(() => {
  observer?.disconnect()
  map?.remove()
  clearTimeout(hintTimer)
  cancelAnimationFrame(animation)
  cancelAnimationFrame(pending)
})
</script>
<template>
  <div class="atlas">
    <canvas ref="land" aria-hidden="true"></canvas>
    <div
      ref="host"
      class="map-host"
      @wheel="wheel"
      role="button"
      tabindex="0"
      :aria-label="
        '点选地图预报范围内的机位，方向键移动选点。' +
        (event.period === 'morning' ? '日出' : '日落') +
        '方向 ' +
        (bearing == null ? '暂无' : bearing + '°')
      "
      @keydown.up.prevent="move(0, -1)"
      @keydown.down.prevent="move(0, 1)"
      @keydown.left.prevent="move(-1, 0)"
      @keydown.right.prevent="move(1, 0)"
      @keydown.enter.prevent="select(origin)"
      @keydown.space.prevent="select(origin)"
    ></div>
    <canvas ref="sky" aria-hidden="true"></canvas>
    <canvas ref="ruler" aria-hidden="true"></canvas>
    <div v-if="outside" class="hint" role="status">请在预报范围内选机位</div>
    <div class="stamp">
      <div class="scale" v-if="visible && values.length">
        <div class="spectrum">
          <i v-for="c in palette(layer)" :key="c" :style="{ background: c }"></i>
        </div>
        <div class="ticks">
          <span v-for="v in legend" :key="v">{{ v }}</span>
        </div>
      </div>
      <span class="timestamp"
        >{{ visible && values.length ? source : '底图' }} · {{ stamp }}
        {{ visible && values.length ? '预报' : '' }}</span
      >
    </div>
    <div class="tools">
      <button aria-label="放大地图" :disabled="zoom >= 16" @click="map.zoomIn()"><Plus /></button>
      <button aria-label="缩小地图" :disabled="zoom <= homeZoom - 1" @click="map.zoomOut()">
        <Minus />
      </button>
      <button aria-label="回到所选城市" @click="reset"><LocateFixed /></button>
      <button aria-label="显示气象图层" :aria-pressed="visible" @click="visible = !visible">
        <Layers />
      </button>
    </div>
    <div class="loc" v-if="point">
      <output
        >机位 · {{ sun }} {{ bearing == null ? '暂无' : bearing + '°' }}<br v-if="reading" />{{
          reading
        }}</output
      ><button aria-label="清除选点" @click="select(undefined)">
        <X :size="15" />
      </button>
    </div>
    <div class="credit">
      <span><Compass :size="13" /> 北向上</span><span v-if="failed">部分底图未加载</span>
      <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer"
        >© OpenStreetMap contributors</a
      >
    </div>
  </div>
</template>
<style scoped>
.atlas {
  position: relative;
  isolation: isolate;
  overflow: hidden;
  min-height: 0;
  color: #f3f7ff;
  background: #112334;
  user-select: none;
}
canvas,
.map-host {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
}
.map-host {
  pointer-events: auto;
  z-index: 0;
  background: transparent;
  cursor: grab;
}
.map-host.leaflet-touch-zoom:not(.leaflet-touch-drag) {
  touch-action: pan-y;
}
.map-host:active {
  cursor: grabbing;
}
.map-host :deep(.leaflet-tile-pane) {
  filter: invert(1) hue-rotate(182deg) grayscale(0.65) brightness(1.5) contrast(0.84);
}
.tools,
.scale,
.timestamp,
.loc {
  background: #101929ed;
  box-shadow: 0 3px 12px #07111f38;
  border: 1px solid #ffffff1f;
  backdrop-filter: blur(10px);
  border-radius: 11px;
}
.tools {
  position: absolute;
  top: 12px;
  right: 12px;
  display: grid;
  overflow: hidden;
}
.tools button,
.loc button {
  width: 38px;
  height: 39px;
  display: grid;
  place-items: center;
}
.tools button + button {
  border-top: 1px solid #ffffff20;
}
.tools button[aria-pressed='true'] {
  color: #8bdbf6;
  background: #5687b63b;
}
.tools svg {
  width: 18px;
}
.stamp {
  position: absolute;
  top: 12px;
  left: 12px;
  pointer-events: none;
  font-size: 11px;
}
.scale {
  padding: 8px 9px 6px;
  width: clamp(206px, 56vw, 245px);
}
.spectrum,
.ticks {
  display: flex;
  overflow: hidden;
  justify-content: space-between;
}
.spectrum {
  border-radius: 4px;
  height: 6px;
  margin-bottom: 4px;
}
.spectrum i {
  flex: 1;
}
.ticks {
  font-size: 10px;
}
.timestamp {
  display: inline-block;
  margin-top: 5px;
  padding: 4px 8px;
  border-radius: 7px;
}
.hint {
  position: absolute;
  z-index: 1;
  left: 50%;
  top: 50%;
  transform: translate(-50%, -50%);
  background: #101929ed;
  padding: 8px 12px;
  border-radius: 10px;
  white-space: nowrap;
  font-size: 13px;
  pointer-events: none;
}
.loc output {
  padding-block: 5px;
  line-height: 1.5;
  text-align: center;
}
.loc {
  position: absolute;
  bottom: 32px;
  left: 50%;
  transform: translateX(-50%);
  padding-left: 10px;
  font-size: 12px;
  white-space: nowrap;
  display: flex;
  align-items: center;
}
.loc button {
  height: 33px;
  width: 31px;
}
.credit {
  position: absolute;
  bottom: 0;
  left: 0;
  right: 0;
  background: linear-gradient(transparent, #0b1423aa);
  padding: 8px 10px 5px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 10px;
  text-shadow: 0 1px 3px #000;
}
.credit span {
  display: flex;
  align-items: center;
  gap: 4px;
}
.credit a {
  color: white;
  text-decoration: underline;
}
</style>
