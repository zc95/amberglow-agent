import { getBaseMap, type BaseMap } from '../../api'
// 每个 5° 底图分区含周边余量，避免跨区接缝。底图来自 Natural Earth。
// 缓存请求本身，让同一区域的并发读取共享结果；失败时移除，允许重试。
const tiles = new Map<string, Promise<BaseMap>>()
/**
 * 查找或请求覆盖当前位置的底图分区。
 * @param center 中心坐标，依次为纬度和经度，单位为度
 */
export function baseMap([lat, lon]: [number, number]) {
  const x = Math.floor(lon / 5)
  const y = Math.floor(lat / 5)
  const id = x + '-' + y
  let pending = tiles.get(id)
  if (!pending) {
    pending = getBaseMap(x, y).catch(() => {
      tiles.delete(id)
      throw new Error('底图加载失败，请重试')
    })
    if (tiles.size >= 6) tiles.delete(tiles.keys().next().value!)
    tiles.set(id, pending)
  }
  return pending
}
