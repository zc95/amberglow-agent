import { glowBand } from '../formatVividness'
import { contours } from 'd3-contour'
import { localName, places } from '../placeIndex'
import type { BaseMap, Field, Frame, VividnessBand } from '../../api'
import { along, read, glowColors, type Geo, type Overlay, type Reference } from './regionGrid'

type Ctx = CanvasRenderingContext2D
type Project = (point: Geo) => { x: number; y: number }
// 逆墨卡托投影把纵向投影值 y 还原为纬度，返回角度。
const latitude = (y: number) => (Math.atan(Math.sinh(y)) * 180) / Math.PI
// 纬度 lat 以度为单位，三角函数要求先转为弧度。
const mercator = (lat: number) => Math.asinh(Math.tan((lat * Math.PI) / 180))
// key 决定图层色带。云量色带与浅色背景的表格分开设计。
export const palette = (key: Overlay) =>
  key === 'glow'
    ? glowColors
    : [
        '#364962',
        '#405c7b',
        '#50779a',
        '#5894b7',
        '#6aadc9',
        '#86c7d9',
        '#a4d9e8',
        '#c2e5ef',
        '#dceff9',
        '#ffffff',
      ]

// 先逆投影再插值，保证高纬地区的选点读数和等值线对齐。只在切换图层时生成。
// 按地图投影把稀疏格点绘制为纹理。放大地图不会提高气象数据的分辨率。
/**
 * 生成可重复贴到地图上的离屏画布。
 * @param frame 包含格网中心、边长和地点的场次帧
 * @param values 从西北角开始逐行排列的数值
 * @param key 决定色带与分档的图层名
 * @param bands 当前快照的火烧云指数分档表
 * @param local 城市火烧云指数校正值，其他图层不传
 */
export function texture(
  frame: Frame,
  values: Field,
  key: Overlay,
  bands: VividnessBand[],
  local?: number | null,
  points: Reference[] = [],
) {
  const canvas = document.createElement('canvas')
  const size = (canvas.height = canvas.width = 1024)
  const ctx = canvas.getContext('2d')!
  // 每个格距细分成 20 段，末尾再加一个端点。增加的是绘制采样密度，原始预报分辨率不变。
  const n = (frame.size - 1) * 20 + 1
  const [lat, lon] = frame.center
  const north = mercator(lat + 1.5),
    south = mercator(lat - 1.5)
  // 画布纵坐标按墨卡托投影均分，先反算纬度再查预报网格，避免放大后图层偏移。
  const samples = Array.from({ length: n * n }, (_, i) => {
    const v = Math.floor(i / n) / (n - 1),
      u = (i % n) / (n - 1)
    return read(
      frame,
      values,
      [latitude(north + (south - north) * v), lon + (u - 0.5) * 3.5],
      local,
      points,
    )
  })
  const colors = palette(key)
  const thresholds = key === 'glow' ? bands.map((band) => band.lower) : colors.map((_, i) => i * 10)
  // 分档内连续着色，低指数只浅染底图，保留水系和道路的对比。
  const lookup = colors.map((hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)))
  const swatch = document.createElement('canvas')
  swatch.height = swatch.width = n
  const pen = swatch.getContext('2d')!
  const image = pen.createImageData(n, n)
  samples.forEach((raw, i) => {
    const offset = i * 4
    if (!Number.isFinite(raw)) {
      const hatch = ((i % n) + Math.floor(i / n)) % 5 === 0
      image.data.set(hatch ? [151, 166, 189, 150] : [39, 52, 73, 138], offset)
      return
    }
    const band =
      key === 'glow'
        ? glowBand(raw, bands)
        : Math.max(
            0,
            thresholds.reduce((index, t, k) => (raw >= t ? k : index), 0),
          )
    // 火烧云指数按图例固定色相，只在档内改变透明度，避免未达阈值就呈现下一档红色。
    const next = key === 'glow' ? band : Math.min(lookup.length - 1, band + 1)
    const r = next === band ? 0 : (raw - thresholds[band]) / (thresholds[next] - thresholds[band])
    for (let j = 0; j < 3; j++) image.data[offset + j] = lookup[band][j] * (1 - r) + lookup[next][j] * r
    image.data[offset + 3] =
      key === 'glow' ? Math.min(212, 30 + 210 * Math.sqrt(raw)) : Math.min(234, 36 + raw * 2)
  })
  pen.putImageData(image, 0, 0)
  ctx.drawImage(swatch, 0.5, 0.5, n - 1, n - 1, 0, 0, size, size)
  // 使用同一批采样值生成等值线，跳过色带下界，避免给整张图描边。
  const shapes = contours().size([n, n]).thresholds(thresholds.slice(1))(samples)
  // 等值线算法把采样点放在像素中心，减去半格后才能与首尾格点对齐。
  const px = (v: number) => ((v - 0.5) * size) / (n - 1)
  ctx.lineJoin = 'round'
  for (const shape of shapes) {
    ctx.beginPath()
    for (const polygon of shape.coordinates)
      for (const ring of polygon) {
        ring.forEach(([x, y], j) => (j ? ctx.lineTo(px(x), px(y)) : ctx.moveTo(px(x), px(y))))
        ctx.closePath()
      }
    ctx.strokeStyle = '#ffeec055'
    ctx.lineWidth = 1.25
    ctx.stroke()
  }
  return canvas
}

/**
 * 绘制在线瓦片下方的地理底图。
 * @param ctx 底图画布上下文
 * @param base 分区内的陆地、水系和边界数据
 * @param project 将纬经度转成容器像素的函数
 * @param w 视口宽度，单位为像素
 * @param h 视口高度，单位为像素
 */
export function terrain(ctx: Ctx, base: BaseMap, project: Project, w: number, h: number) {
  ctx.fillStyle = '#102536'
  ctx.fillRect(0, 0, w, h)
  /**
   * 向当前路径追加一条折线。
   * @param points 矢量数据按经度、纬度排列，投影时要交换顺序
   */
  function line(points: number[][]) {
    points.forEach(([lon, lat], i) => {
      const p = project([lat, lon])
      if (!i) ctx.moveTo(p.x, p.y)
      else ctx.lineTo(p.x, p.y)
    })
  }
  ctx.lineWidth = 1
  ctx.strokeStyle = '#6c96a9'
  for (const group of [base.land, base.lakes]) {
    ctx.fillStyle = group === base.land ? '#263344' : '#102536'
    for (const polygon of group) {
      ctx.beginPath()
      polygon.forEach((ring) => {
        line(ring)
        ctx.closePath()
      })
      // 交替填充外环和内环，让湖中岛等嵌套区域保留正确的底色。
      ctx.fill('evenodd')
      ctx.stroke()
    }
  }
  ctx.beginPath()
  base.rivers.forEach(line)
  ctx.strokeStyle = '#5283a1'
  ctx.stroke()
  ctx.setLineDash([4, 3])
  ctx.beginPath()
  base.boundaries.forEach(line)
  ctx.strokeStyle = '#a1aabd'
  ctx.stroke()
  ctx.setLineDash([])
}

/**
 * 选出附近可标注的地名，优先展示城市。
 * @param city 需要排除的当前地点键
 * @param center 筛选中心，按纬度、经度排列
 */
export function towns(city: string, center: Geo) {
  // 给区县增加排序偏移量，优先为市级地名预留屏幕空间。
  const rank = (p: { code: string; lat: number; lon: number }) =>
    (p.code.endsWith('00') ? 0 : 20) + Math.hypot(p.lat - center[0], p.lon - center[1])
  return [...places.values()]
    .filter(
      (p) =>
        p.selectable &&
        p.key !== city &&
        Math.abs(p.lat - center[0]) < 3 &&
        Math.abs(p.lon - center[1]) < 4,
    )
    .sort((a, b) => rank(a) - rank(b))
}

export interface PlaceHit {
  x: number
  y: number
  radius: number
  location: Geo
}

/**
 * 在独立画布上绘制地名和方向标尺。
 * @param ctx 标尺层上下文
 * @param project 将地理坐标转换为屏幕坐标的函数
 * @param w 可见宽度，单位为像素
 * @param h 可见高度，单位为像素
 * @param city 原点旁显示的地点文字
 * @param nearby 按优先级排列的候选地名
 * @param origin 标尺起点的纬度、经度
 * @param bearing 从正北顺时针计算的方位角，缺测时为空
 * @param sun 日出或日落标签
 * @param zoom 当前地图缩放级别，决定是否显示区县地名
 * @param progress 标尺展开比例，0 为起点，1 为完整长度
 */
export function landmarks(
  ctx: Ctx,
  project: Project,
  w: number,
  h: number,
  city: string,
  nearby: ReturnType<typeof towns>,
  origin: Geo,
  bearing: number | null,
  sun: string,
  zoom: number,
  progress: number,
  readings: Map<string, string>,
  pins: { x: number; y: number }[] = [],
) {
  // 记录已占用的屏幕矩形，后画的地名要避开已有文字和控件。
  const toolsLeft = w - 56
  const boxes: number[][] = [
    [0, 0, Math.min(290, toolsLeft - 4), 92],
    [toolsLeft, 0, w, 184],
    [0, h - 25, w, h],
    // 给助手标注和锚点留出空间，避免旁边的地名读数贴在标注上。
    ...pins.map(({ x, y }) => [x - 45, y - 42, x + 45, y + 8]),
  ]
  const { x, y } = project(origin)
  /**
   * 绘制带描边的标签并记录占用空间。
   * @param name 标签文字
   * @param tx 锚点横坐标，单位为像素
   * @param ty 锚点纵坐标，单位为像素
   * @param color 文字颜色
   * @param sz 字号，单位为像素
   * @param force 是否允许跳过避让检查
   */
  function text(name: string, tx: number, ty: number, color: string, sz: number, force = false) {
    ctx.font = '600 ' + sz + 'px -apple-system,"PingFang SC",sans-serif'
    const r = ctx.measureText(name).width / 2 + 4
    if (
      !force &&
      (tx < r ||
        tx > w - r ||
        ty < 10 ||
        ty > h - 10 ||
        boxes.some(([l, t, b, d]) => tx + r > l && tx - r < b && ty + 10 > t && ty - 10 < d))
    )
      return false
    boxes.push([tx - r, ty - 11, tx + r, ty + 11])
    ctx.strokeStyle = '#101827e6'
    ctx.lineWidth = 3.5
    ctx.strokeText(name, tx, ty)
    ctx.fillStyle = color
    ctx.fillText(name, tx, ty)
    return true
  }
  ctx.textAlign = 'center'
  ctx.textBaseline = 'middle'
  ctx.lineJoin = 'round'
  // 地理方位从正北顺时针增加，屏幕纵轴向下，因此纵向分量取负余弦。
  const rad = ((bearing ?? 90) * Math.PI) / 180
  const dx = Math.sin(rad),
    dy = -Math.cos(rad)
  const side = dx < 0 ? -1 : 1
  if (bearing !== null) {
    // 分别计算射线与水平、垂直边界的交点距离，取最先碰到的一边。
    const edgeX = (dx > 0 ? w - x : -x) / dx
    const edgeY = dy === 0 ? Infinity : (dy > 0 ? h - y : -y) / dy
    const length =
      progress === 1 ? Math.hypot(w, h) * 1.3 : Math.max(0, Math.min(edgeX, edgeY) + 10) * progress
    // 在原点沿太阳方向试走一千米，用投影后的长度估算当前比例尺。
    const pixelsPerKm = Math.hypot(
      project(along(origin, bearing, 1)).x - x,
      project(along(origin, bearing, 1)).y - y,
    )
    // 优先选择能让相邻刻度至少间隔 48 像素的最小档位。
    const step =
      [0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 25, 50, 100, 200].find((n) => n * pixelsPerKm >= 48) ?? 250
    const end = Math.min(500 * progress, length / pixelsPerKm)
    ctx.beginPath()
    ctx.moveTo(x, y)
    // 沿球面等距取样再投影，长距离方向线可能呈现自然弯曲。
    for (let k = 1; k <= 32; k++) {
      const pt = project(along(origin, bearing, (end * k) / 32))
      ctx.lineTo(pt.x, pt.y)
    }
    // 先绘制垂直于方向的短刻度，暂存位置，等线条描边后再叠加文字。
    const ticks = []
    for (let i = 1; i * step <= end; i++) {
      const dist = i * step
      const p = project(along(origin, bearing, dist))
      ticks.push({ p, dist })
      ctx.moveTo(p.x - dy * 4, p.y + dx * 4)
      ctx.lineTo(p.x + dy * 4, p.y - dx * 4)
    }
    ctx.strokeStyle = '#151b2c'
    ctx.lineWidth = 4
    ctx.stroke()
    ctx.strokeStyle = '#fff5d9'
    ctx.lineWidth = 1.8
    ctx.stroke()
    for (const { p, dist } of ticks)
      text(
        dist < 1 ? Math.round(dist * 1000) + ' m' : Number(dist.toFixed(1)) + ' km',
        p.x - dy * 16 * side,
        p.y + dx * 16 * side,
        '#fff9e8',
        10,
      )
  }
  ctx.beginPath()
  ctx.arc(x, y, 6, 0, 2 * Math.PI)
  ctx.fillStyle = '#ff804b'
  ctx.fill()
  ctx.strokeStyle = 'white'
  ctx.lineWidth = 3
  ctx.stroke()
  boxes.push([x - 9, y - 9, x + 9, y + 9])
  text(localName(city), x - 11 * side, y + (dy > 0 ? -20 : 20), '#ffffff', 15, true)
  if (bearing !== null) {
    ctx.save()
    ctx.globalAlpha = Math.min(1, progress * 3)
    // 窄屏朝右时为方位文字预留半个标签的宽度，避免被工具栏挡住。
    const room = dx > 0 ? toolsLeft - x : x
    const distance = Math.max(44, Math.min(72, room - 38))
    const tx = x + dx * distance + dy * side * 15
    const ty = y + dy * distance - dx * side * 15
    ctx.translate(tx, ty)
    // 让文字沿方向线排列，向西时翻转基准方向以免标签倒置。
    ctx.rotate(Math.atan2(dy * side, dx * side))
    text(sun + ' ' + bearing + '°', 0, 0, '#ffd18f', 12, true)
    ctx.restore()
    boxes.push([tx - 42, ty - 26, tx + 42, ty + 26])
  }
  const hits: PlaceHit[] = []
  // 先避开标尺和已有标签，放大到区县级别再尝试标注较小地点。
  for (const p of nearby) {
    const pt = project([p.lat, p.lon])
    const major = p.code.endsWith('00')
    const value = readings.get(p.key)
    if (!major && value == null && zoom < 8.3) continue
    if (Math.abs((pt.x - x) * dy - (pt.y - y) * dx) < 20 && (pt.x - x) * dx > 0) continue
    if (
      text(
        value == null ? p.short : p.short + ' ' + value,
        pt.x,
        pt.y + 11,
        major ? '#f3f6ff' : '#d5e2f0',
        major ? 13 : 11,
      )
    ) {
      ctx.beginPath()
      if (value != null)
        hits.push({
          x: pt.x,
          y: pt.y,
          radius: pt.x - boxes[boxes.length - 1][0],
          location: [p.lat, p.lon],
        })
      ctx.arc(pt.x, pt.y, major ? 2.6 : 1.8, 0, Math.PI * 2)
      ctx.fill()
      ctx.strokeStyle = '#1b2739'
      ctx.lineWidth = 1
      ctx.stroke()
    }
  }
  return hits
}
