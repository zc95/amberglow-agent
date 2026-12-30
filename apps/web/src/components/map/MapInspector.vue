<script setup lang="ts">
import { ref, computed, onBeforeUnmount, onMounted, watch } from 'vue'
import { Plus, Minus, LocateFixed, Layers, Compass, X } from 'lucide-vue-next'
import { getPosition, getTimes } from 'suncalc'
import L from 'leaflet'
import { useComparisonMap } from '../../composables/useComparisonMap'
import { useMapInteractions } from '../../composables/useMapInteractions'
import 'leaflet/dist/leaflet.css'
import type { BaseMap, Frame, Field, Forecast, Model, VividnessBand } from '../../api'
import { texture, terrain, towns, landmarks, palette, type PlaceHit } from '../../utils/map/mapRenderer'
import { localName } from '../../utils/placeIndex'
import {
  coveragePan,
  overlays,
  read,
  references,
  type Geo,
  type Overlay,
} from '../../utils/map/regionGrid'
import { formatVividness, grade, indexRange } from '../../utils/formatVividness'
import { time } from '../../utils/time'

const props = defineProps<{
  base: BaseMap
  bands: VividnessBand[]
  frame: Frame
  event: Forecast
  values: Field
  layer: Overlay
  source: Model
}>()
const host = ref<HTMLElement>()
// 底图、太阳标尺、气象纹理分层，动画只需清理标尺所在画布。
const land = ref<HTMLCanvasElement>(),
  ruler = ref<HTMLCanvasElement>(),
  sky = ref<HTMLCanvasElement>()
// 区县实际坐标与网格中心可能不同，标尺从所选地点出发。
const origin = props.frame.location ?? props.frame.center
const [lat, lon] = props.frame.center
// 服务端格网南北跨度 3°、东西跨度 3.5°，选点和贴图共用同一边界。
let hits: PlaceHit[] = []
const bounds = L.latLngBounds([lat - 1.5, lon - 1.75], [lat + 1.5, lon + 1.75])
const { zoom, homeZoom, street, failed, point, outside, visible, select, move, wheel, reset, getMap } =
  useMapInteractions(
    host,
    origin,
    bounds,
    schedule,
    ({ x, y }) =>
      hits.find(
        (h) =>
          (Math.abs(x - h.x) <= h.radius && Math.abs(y - h.y - 11) <= 9) ||
          Math.hypot(x - h.x, y - h.y) <= 6,
      )?.location,
  )
const { active: comparison, clear, focusPlace } = useComparisonMap()
const townsInView = towns(props.event.city, origin)
const markers = computed(() => {
  const current = comparison.value
  if (!current) return []
  return current.places.filter((p) => !current.focus || current.focus === p.key)
})
const nearby = computed(() => townsInView.filter((t) => !markers.value.some((m) => m.key === t.key)))
const pixels = ref<L.Point[]>([])

// 标记上方要为图例预留空间，右侧避开工具栏，底部避开署名。
const paddingTopLeft = L.point(60, 130)
const paddingBottomRight = L.point(110, 42)

// 组件可能在点击卡片后才异步挂载。只使用此时仍有效的选择。
function locate() {
  const map = getMap()
  if (!comparison.value) {
    reset()
  } else {
    select(undefined)
    const positions = markers.value.map((m) => m.position)
    if (positions.length === 1) {
      map.setView(positions[0], Math.max(homeZoom.value, 9), { animate: false })
    } else {
      map.fitBounds(positions, {
        paddingTopLeft,
        paddingBottomRight,
        maxZoom: 14,
        animate: false,
      })
    }
    // 用定位后的实际投影计算缺口，只移动视野，不改变标记坐标和气象层边界。
    const size = map.getSize()
    const nw = map.latLngToContainerPoint(bounds.getNorthWest())
    const se = map.latLngToContainerPoint(bounds.getSouthEast())
    const pins = positions.map((p) => map.latLngToContainerPoint(p))
    const shift = (axis: 'x' | 'y') =>
      coveragePan(
        nw[axis],
        se[axis],
        size[axis],
        pins.map((p) => p[axis]),
        paddingTopLeft[axis],
        paddingBottomRight[axis],
      )
    const offset = L.point(shift('x'), shift('y'))
    if (offset.x || offset.y) map.panBy(offset, { animate: false })
  }
  schedule()
}
onMounted(() => {
  if (comparison.value) locate()
})
watch(comparison, locate)
function goHome() {
  if (comparison.value) clear()
  else reset()
}

const points = computed(() => (props.layer === 'glow' ? references(props.frame, props.source) : []))
const readings = computed(() => {
  const values = new Map<string, string>()
  if (visible.value)
    for (const p of points.value)
      if (p.value != null) values.set(p.key, formatVividness(p.value, props.bands))
  return values
})
// 只有火烧云指数使用城市单点校正，云量直接使用网格。
const localGlow = computed(() =>
  props.layer === 'glow' ? props.event.outlooks[props.source].vividness_index : null,
)
const legend = computed(() =>
  props.layer === 'glow' ? props.bands.map((band) => band.percent) : [0, 50, 100],
)
const stamp = computed(
  () => props.event.day.slice(5).replace('-', '/') + ' ' + time(props.event.valid_at),
)
let pending = 0
let image: HTMLCanvasElement
// 拖动和缩放一帧内可能触发多次事件，合并到下一次屏幕刷新再绘制。
function schedule() {
  if (!pending)
    pending = requestAnimationFrame(() => {
      pending = 0
      paint()
    })
}
/**
 * 准备清空后的二维绘图上下文。
 * @param el 目标画布元素
 * @param w 容器宽度，单位为 CSS 像素
 * @param h 容器高度，单位为 CSS 像素
 */
function context(el: HTMLCanvasElement, w: number, h: number) {
  // 画布按设备像素比放大以保持线条清晰，限制倍率以控制多层画布占用的内存。
  const dpr = Math.min(3, window.devicePixelRatio || 1)
  if (el.width !== Math.round(w * dpr) || el.height !== Math.round(h * dpr)) {
    el.width = Math.round(w * dpr)
    el.height = Math.round(h * dpr)
  }
  const ctx = el.getContext('2d')!
  // 每次覆盖变换矩阵，避免连续重绘让倍率反复相乘。
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.clearRect(0, 0, w, h)
  return ctx
}
/** 在同一投影下依次绘制地形、预报纹理和标尺。 */
function paint() {
  if (!land.value || !sky.value || !zoom.value) return
  const map = getMap()
  const { x: w, y: h } = map.getSize()
  const offset = map.layerPointToContainerPoint(L.point(0, 0)).subtract(map.getPixelOrigin())
  // 投影先得到世界像素，再叠加当前视野偏移，转换成画布坐标。
  const project = (p: Geo) => map.project(p).add(offset)
  const ctx = context(sky.value, w, h)
  const background = context(land.value, w, h)
  pixels.value = markers.value.map((m) => project(m.position))
  terrain(background, props.base, project, w, h)
  // 西北、东南两角分别决定气象纹理的左上角和右下角。
  const nw = map.latLngToContainerPoint(bounds.getNorthWest())
  const se = map.latLngToContainerPoint(bounds.getSouthEast())
  if (visible.value && props.values.length) {
    // 街道级别降低覆盖层浓度，方便辨认道路与机位。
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
// 默认使用预报里的太阳方位。临时机位要先按新坐标算日出日落，再求该时刻的方位。
const bearing = computed(() => {
  if (!point.value) return props.event.bearing
  const [lat, lon] = point.value
  const day = new Date(props.event.day + 'T12:00:00+08:00')
  // 以海拔零米、北京时间偏移 480 分钟计算临时机位的日出日落。
  const times = getTimes(day, lat, lon, 0, 480)
  const at = props.event.period === 'morning' ? times.sunrise : times.sunset
  return at ? (Math.round(getPosition(at, lat, lon).azimuth * 10) / 10) % 360 : null
})
let animation = 0
let progress = 1
// 动画仅更新标尺层，底图和预报纹理不随每帧重绘。
function paintRuler() {
  if (!ruler.value || !zoom.value) return
  const map = getMap()
  const { x: w, y: h } = map.getSize()
  const offset = map.layerPointToContainerPoint(L.point(0, 0)).subtract(map.getPixelOrigin())
  hits = landmarks(
    context(ruler.value, w, h),
    (p) => map.project(p).add(offset),
    w,
    h,
    point.value ? '机位' : props.event.city,
    // 街道瓦片自带地名，加载成功时不再绘制本地标签。
    street.value && !failed.value ? [] : nearby.value,
    point.value ?? origin,
    bearing.value,
    sun.value,
    zoom.value,
    progress,
    readings.value,
    pixels.value,
  )
}
/** 中止上一轮动画，从新机位重新展开太阳方向标尺。 */
function unfold() {
  cancelAnimationFrame(animation)
  const start = performance.now()
  const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches
  /**
   * 绘制一次标尺动画并按需请求下一帧。
   * @param now 与 performance.now 同一时间基准的毫秒时间戳
   */
  function frame(now: number) {
    // 以经过的毫秒数决定动画进度，避免不同刷新率的屏幕上展开速度不同。
    const t = reduced ? 1 : Math.min(1, Math.max(0, now - start) / 580)
    // 二次缓出让标尺先快速伸展，接近终点时逐渐减速。
    progress = 1 - (1 - t) ** 2
    paintRuler()
    if (t < 1) animation = requestAnimationFrame(frame)
  }
  frame(start)
}
// 关闭气象层时仍保留机位方向，但隐藏没有图层可对照的读数。
const reading = computed(() => {
  const p = point.value
  if (!p || !visible.value) return ''
  const value = read(props.frame, props.values, p, localGlow.value, points.value)
  const at = (q: Geo) => p[0] === q[0] && p[1] === q[1]
  const key = at(origin) ? props.event.city : points.value.find((q) => at(q.location))?.key
  const result = !Number.isFinite(value)
    ? '暂无数据'
    : props.layer === 'glow'
      ? overlays.glow + ' ' + formatVividness(value, props.bands) + ' · ' + grade(value, props.bands)
      : '云量 ' + Math.round(value) + '%'
  return (
    (key ? localName(key) + ' · ' : '插值估算 · ') +
    p[0].toFixed(3) +
    '°N · ' +
    p[1].toFixed(3) +
    '°E\n' +
    result
  )
})
/** 切换数据后重建纹理，保留用户对图层显隐的选择。 */
function redraw() {
  // 仅在数据或图层变化时生成纹理。平移和缩放直接复用这张图像。
  image = texture(props.frame, props.values, props.layer, props.bands, localGlow.value, points.value)
  schedule()
}
// 数据改变重建纹理，显隐只重绘，机位和日期变化只重启动画。
watch(() => [props.values, props.layer, props.event, props.bands, localGlow.value, points.value], redraw)
watch(visible, schedule)
watch([point, sun, () => props.event.day], unfold)
onMounted(redraw)
// 分别取消标尺动画和排队中的全图绘制。
onBeforeUnmount(() => {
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
    <template v-for="(marker, i) in markers" :key="marker.key">
      <button
        v-if="pixels[i]"
        class="comparison-pin"
        :style="{ left: pixels[i].x + 'px', top: pixels[i].y + 'px' }"
        :aria-label="[localName(marker.key), marker.glow_index ?? '—', marker.source].join(' · ')"
        @click="focusPlace(marker.key)"
      >
        <span>{{ localName(marker.key) }}</span> {{ marker.glow_index ?? '—' }}
      </button>
    </template>
    <div v-if="outside" class="hint" role="status">请在预报范围内选机位</div>
    <div class="stamp">
      <div class="scale" v-if="visible && values.length">
        <div class="spectrum">
          <i v-for="c in palette(layer)" :key="c" :style="{ background: c }"></i>
        </div>
        <div class="ticks" :class="{ glow: layer === 'glow' }">
          <span
            v-for="(v, i) in legend"
            :key="v"
            :aria-label="layer === 'glow' ? indexRange(bands, i) + ' ' + bands[i].label : v + '%'"
            >{{ v }}<small v-if="layer !== 'glow'">%</small></span
          >
          <span v-if="layer === 'glow'" aria-hidden="true">100</span>
        </div>
      </div>
      <span class="timestamp"
        >{{ visible && values.length ? source : '底图' }} · {{ stamp }}
        {{ visible && values.length ? '预报' : '' }}</span
      >
    </div>
    <div class="tools">
      <button aria-label="放大地图" :disabled="zoom >= 16" @click="getMap().zoomIn()"><Plus /></button>
      <button aria-label="缩小地图" :disabled="zoom <= homeZoom - 1" @click="getMap().zoomOut()">
        <Minus />
      </button>
      <button aria-label="回到所选城市" @click="goHome"><LocateFixed /></button>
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
      <span
        ><Compass :size="13" aria-label="北向上" /><span :class="{ compact: failed }">北向上</span></span
      >
      <span v-if="failed">部分底图未加载</span>
      <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer"
        >© OpenStreetMap contributors</a
      >
    </div>
  </div>
</template>
<style scoped>
.atlas {
  container-type: inline-size;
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
  border-radius: var(--radius-control);
}
.comparison-pin {
  position: absolute;
  display: flex;
  gap: 4px;
  max-width: 108px;
  transform: translate(-50%, calc(-100% - 8px));
  white-space: nowrap;
  border-radius: 7px;
  padding: 5px 8px;
  background: #fff9f4;
  color: #862e14;
  border: 1px solid #fff;
  font-size: 13px;
  font-weight: 650;
  line-height: 18px;
  box-shadow: 0 1px 7px #12152270;
}
.comparison-pin span {
  overflow: hidden;
  text-overflow: ellipsis;
}
.comparison-pin::after {
  content: '';
  position: absolute;
  top: calc(100% + 3px);
  left: 50%;
  transform: translateX(-50%);
  height: 8px;
  width: 8px;
  border-radius: 50%;
  border: 2px solid #fff;
  background: #b53b17;
  box-shadow: 0 1px 4px #0008;
}
.comparison-pin:hover,
.comparison-pin:focus-visible {
  z-index: 1;
  background: #ffebdb;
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
  /* 按地图实际宽度给右侧工具栏留空。 */
  width: min(274px, 100% - 74px);
  pointer-events: none;
  font-size: 11px;
}
.scale {
  padding: 8px 12px 6px;
}
.spectrum,
.ticks {
  display: flex;
  justify-content: space-between;
}
.spectrum {
  overflow: hidden;
  border-radius: var(--radius-track);
  height: 6px;
  margin-bottom: 4px;
}
.spectrum i {
  flex: 1;
}
.ticks {
  font-size: 10px;
}
/* 每个颜色分界标出下一档的起点，末端 100 与最后一档共用色块。 */
.ticks.glow span {
  display: flex;
  justify-content: center;
  width: 0;
  font-size: 11px;
  letter-spacing: normal;
}
/* 窄地图隔档标数。保留每个刻度的占位和读屏说明，数字仍对准原来的色带边界。 */
@container (max-width: 400px) {
  .ticks.glow span:nth-child(even):not(:last-child) {
    opacity: 0;
  }
}
.ticks small {
  color: inherit;
  font-size: 10px;
}
.timestamp {
  display: inline-block;
  margin-top: 5px;
  padding: 4px 8px;
  border-radius: var(--radius-tag);
}
.hint {
  position: absolute;
  z-index: 1;
  left: 50%;
  top: 50%;
  transform: translate(-50%, -50%);
  background: #101929ed;
  padding: 8px 12px;
  border-radius: var(--radius-control);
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
  width: max-content;
  max-width: calc(100% - 24px);
  left: 50%;
  transform: translateX(-50%);
  padding-left: 10px;
  font-size: 12px;
  white-space: pre-line;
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
/* 窄屏出现底图警告时，保留方向图标和完整署名。 */
@container (max-width: 315px) {
  .credit .compact {
    display: none;
  }
  .credit {
    padding-inline: 7px;
    letter-spacing: normal;
  }
}
</style>
