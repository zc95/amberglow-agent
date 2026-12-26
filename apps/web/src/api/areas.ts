import { request } from './http'
import type { PlaceRecord } from '../types/api'

// 启动时一次获取目录，后续输入地名和拼音均在浏览器中匹配。
/** 读取省市区县目录，供页面一次性建立搜索索引。 */
export function getAreas() {
  return request<PlaceRecord[]>({ url: '/areas', method: 'GET' })
}
