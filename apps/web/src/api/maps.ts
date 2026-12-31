import { request } from './http'
import type { BaseMap, Region } from '../types/api'

// 底图按分区缓存，气象图层按快照查询，两者的失效时间不同。
/**
 * 请求本地矢量底图。
 * @param x 经度除以 5 后向下取整的列号
 * @param y 纬度除以 5 后向下取整的行号
 */
export function getBaseMap(x: number, y: number) {
  return request<BaseMap>({ url: `/maps/base/${x}/${y}`, method: 'GET' })
}

/**
 * 按预报快照获取各场次的区域网格。
 * @param snapshotId 后端生成的快照标识
 */
export function getMap(snapshotId: string, signal?: AbortSignal, preview = false) {
  return request<Region>({
    url: `/maps/${snapshotId}`,
    method: 'GET',
    params: preview ? { preview: true } : undefined,
    signal,
  })
}
