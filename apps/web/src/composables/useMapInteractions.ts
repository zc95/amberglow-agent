import { type Ref, ref, onBeforeUnmount, onMounted } from 'vue'
import L from 'leaflet'
import type { Geo } from '../utils/map/regionGrid'

// 每个地图实例独立维护视野和临时机位。视野改变时只通知组件重绘，不重新拉取预报。
/**
 * 管理一张地图的视野、手势与临时机位。
 * @param host Leaflet 挂载容器的模板引用
 * @param origin 城市原点，按纬度、经度排列
 * @param bounds 可选机位的经纬度范围
 * @param schedule 将多次地图事件合并为一次画布重绘的回调
 */
export function useMapInteractions(
  host: Ref<HTMLElement | undefined>,
  origin: Geo,
  bounds: L.LatLngBounds,
  schedule: () => void,
  hitPlace: (point: L.Point) => Geo | undefined,
) {
  // Leaflet 实例和观察器只在当前组件内使用，避免 Vue 深度代理地图内部对象。
  let map: L.Map
  let observer: ResizeObserver
  // 分别记录当前级别、复位级别、临时机位及气象层显隐状态。
  const zoom = ref(0),
    homeZoom = ref(0),
    point = ref<Geo>(),
    visible = ref(true)
  // 街道级别优先显示瓦片地名。瓦片失败时改用本地地名。
  const street = ref(false),
    failed = ref(false)
  const outside = ref(false)
  let hintTimer: number
  // 临时机位只影响地图读数和太阳方向，不修改预报页选中的城市。
  /**
   * 选点成功返回 true，越界时保留原机位。
   * @param p 候选机位的纬度和经度，传 undefined 清除选点
   */
  function select(p: Geo | undefined) {
    clearTimeout(hintTimer)
    // 可拖动的范围大于可选点的范围，越界只提示，保留上一次有效机位。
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
  /**
   * 用方向键移动临时机位。
   * @param dx 水平步数，向右为正，每步 32 像素
   * @param dy 垂直步数，向下为正，每步 32 像素
   */
  function move(dx: number, dy: number) {
    const p = point.value ?? origin
    // 方向键每次移动固定屏幕距离，转换回经纬度后，放大地图即可更精细地选点。
    const next = map.containerPointToLatLng(map.latLngToContainerPoint(p).add([dx * 32, dy * 32]))
    select([next.lat, next.lng])
  }
  /**
   * 处理以指针为中心的地图缩放。
   * @param e 包含修饰键、指针位置和滚动量的滚轮事件
   */
  function wheel(e: WheelEvent) {
    // 普通滚轮交给页面滚动，带修饰键时才以鼠标所在位置为中心缩放地图。
    if (!e.ctrlKey && !e.metaKey) return
    e.preventDefault()
    // 每次滚动最多改变一级，触控板的小幅滚动仍保留小数。
    const zoomDelta = Math.max(-1, Math.min(1, -e.deltaY / 60))
    map.setZoomAround(map.mouseEventToContainerPoint(e), map.getZoom() + zoomDelta)
  }
  // 清除临时机位并立即回到城市中心，避免复位动画与标尺展开同时执行。
  function reset() {
    select(undefined)
    map.setView(origin, homeZoom.value, { animate: false })
  }
  /** 根据容器重新计算地图尺寸和复位级别。 */
  function resize() {
    if (!host.value?.clientWidth || !host.value.clientHeight) return
    // 容器尺寸可能变化而窗口大小不变，先让 Leaflet 重新测量，再计算合适的缩放级别。
    map.invalidateSize({ pan: true, animate: false })
    // 以格点范围适配首屏，用户手动缩放后不因抽屉高度变化而重置。
    const fit = map.getBoundsZoom(bounds, true)
    homeZoom.value = Math.min(8.5, fit + 0.25)
    // 允许从初始视野再缩小一级，避免气象范围缩成一小块。
    map.setMinZoom(homeZoom.value - 1)
    if (!zoom.value) reset()
    schedule()
  }
  onMounted(() => {
    // 按主要指针精度识别触控设备，避免只根据屏幕宽度判断交互方式。
    const touch = window.matchMedia('(pointer: coarse)').matches
    // 挂载后 host 已指向真实 DOM。第二个参数控制地图自带的交互与视野限制。
    map = L.map(host.value!, {
      // 组件右侧已有放大、缩小按钮，关闭内置控件。
      zoomControl: false,
      // 版权链接由地图底部统一展示，避免重复覆盖画布。
      attributionControl: false,
      // 方向键留给临时机位，禁止 Leaflet 同时平移底图。
      keyboard: false,
      // 手机单指滚动正文，双指平移缩放。桌面保留拖动，按住修饰键再滚轮缩放。
      dragging: !touch,
      // 触屏连续点选机位时不放大，桌面保留双击缩放。
      doubleClickZoom: !touch,
      // 滚轮由 wheel 统一判定修饰键，避免触发两次缩放。
      scrollWheelZoom: false,
      // 缩放后立即按新投影重画 Canvas，避免瓦片动画期间两层错位。
      zoomAnimation: false,
      // 双指缩放到城市范围时直接停下，避免松手后回弹。
      bounceAtZoomLimits: false,
      // 缩放结束吸附到最近的四分之一级，允许非整数比例适配容器。
      zoomSnap: 0.25,
      // 点击加减按钮每次改变一级，与吸附间隔分开设置。
      zoomDelta: 1,
      // 地图可放大的上限，和右侧按钮的禁用条件一致。
      maxZoom: 16,
      // 四边分别扩展原宽高的 45%，允许查看边缘地形，不扩大有效预报区。
      maxBounds: bounds.pad(0.45),
      // 阻力系数取上限，拖动中也限制越界。
      maxBoundsViscosity: 1,
    })
    // 模板中的 z 是缩放级别，x、y 是该级别下的瓦片列号和行号。
    const tiles = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      // 仅发送站点来源，避免页面路径或查询参数随瓦片请求传出。
      referrerPolicy: 'origin',
      // 瓦片层与地图使用相同的最高级别，避免放大后底图消失。
      maxZoom: 16,
      // 等平移停止再补瓦片，减少拖动过程中的网络请求。
      updateWhenIdle: true,
      // 在视野外多保留一圈已加载瓦片，短距离回拖时可以复用。
      keepBuffer: 1,
      // 跨越世界边界时不重复铺设同一份底图。
      noWrap: true,
    })
    // 在线瓦片加载失败时通知标尺层恢复本地地名，保留基本的方位参照。
    tiles.on('tileerror', () => {
      failed.value = true
    })
    map
      // 拖动和缩放期间复用同一个逐帧重绘入口。
      .on('move zoom', schedule)
      .on('moveend', () => {
        if (zoom.value === map.getZoom()) return
        zoom.value = map.getZoom()
        // 达到 9 级时道路和地名更重要，恢复底图不透明度。
        street.value = zoom.value >= 9
        // 首次确定视野后再挂载瓦片，后续缩放只调整透明度。
        if (!map.hasLayer(tiles)) {
          failed.value = false
          tiles.addTo(map)
        }
        tiles.setOpacity(street.value ? 1 : 0.5)
      })
      .on('click', (e: L.LeafletMouseEvent) => {
        // 以屏幕像素设置 8 像素吸附半径，放大后仍容易点中原点。
        const onOrigin = e.containerPoint.distanceTo(map.latLngToContainerPoint(origin)) <= 8
        if (select(onOrigin ? origin : (hitPlace(e.containerPoint) ?? [e.latlng.lat, e.latlng.lng])))
          visible.value = true
      })
    resize()
    // 卡片宽度也会随页面布局变化，不能只监听窗口 resize。
    observer = new ResizeObserver(resize)
    observer.observe(host.value!)
  })
  // 移除尺寸监听、地图内部事件和越界提示计时器，防止切换城市后继续回调。
  onBeforeUnmount(() => {
    observer?.disconnect()
    map?.remove()
    clearTimeout(hintTimer)
  })
  return {
    zoom,
    homeZoom,
    street,
    failed,
    point,
    outside,
    visible,
    select,
    move,
    wheel,
    reset,
    getMap: () => map,
  }
}
