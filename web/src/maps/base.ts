// 每个 5° 底图分区含周边余量，避免跨区接缝。底图来自 Natural Earth。
export interface BaseMap {
  land: number[][][][]
  lakes: number[][][][]
  rivers: number[][][]
  boundaries: number[][][]
}
const tiles = new Map<string, Promise<BaseMap>>()
export function baseMap([lat, lon]: [number, number]) {
  const id = Math.floor(lon / 5) + '-' + Math.floor(lat / 5)
  let pending = tiles.get(id)
  if (!pending) {
    pending = fetch('/geo/' + id + '.json')
      .then(async (r) => {
        if (!r.ok) throw new Error('底图加载失败，请重试')
        return (await r.json()) as BaseMap
      })
      .catch((e) => {
        tiles.delete(id)
        throw e
      })
    if (tiles.size >= 6) tiles.delete(tiles.keys().next().value!)
    tiles.set(id, pending)
  }
  return pending
}
