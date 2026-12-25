import type { PlaceRecord } from '../types/api'

export interface Place extends Omit<PlaceRecord, 'syllables'> {
  terms: string[]
}
export const places = new Map<string, Place>()
// 行政区码用于查上下级，查询键用于找回用户选中的地点，两者分别建立索引。
const byKey = new Map<string, Place>()
const children = new Map<string, Place[]>()
const suffixes: Record<string, string> = { 市: 'shi', 区: 'qu', 县: 'xian', 旗: 'qi' }
let index: { place: Place; combined: string[] }[] = []

// 行政区代码用于逐级浏览，业务 key 用于查询与恢复历史选择。
/**
 * 建立行政树、地点查询和多种拼音搜索索引。
 * @param records 接口返回的完整行政区目录，不能为空
 */
export function initializePlaces(records: PlaceRecord[]) {
  if (!Array.isArray(records) || !records.length) throw new Error('城市目录为空')
  places.clear()
  byKey.clear()
  children.clear()
  for (const { code, key, parent, name, short, syllables, lat, lon, selectable } of records) {
    // 保留简称、全称、全拼、首字母和区划代码，输入时只需处理查询词。
    const terms = [
      short,
      name,
      syllables.replaceAll(' ', '').replaceAll('ü', 'v'),
      syllables
        .split(' ')
        .map((s) => s[0])
        .join(''),
      code,
    ]
    // 补齐市、区等后缀的读音，让带后缀的拼音和首字母也能命中。
    const suffix = name.startsWith(short) && suffixes[name.slice(short.length)]
    if (suffix) terms.push(terms[2] + suffix, terms[3] + suffix[0])
    const place = {
      code,
      key,
      parent,
      name,
      short,
      lat,
      lon,
      selectable,
      terms,
    }
    places.set(code, place)
    if (place.selectable) byKey.set(key, place)
    const list = children.get(parent) ?? []
    list.push(place)
    children.set(parent, list)
  }
  // 所有父节点入表后再拼接完整路径和最后两级，支持省市区连写和市区连写。
  index = Array.from(places.values(), (place) => {
    const path = pathTo(place)
    const combined = place.terms.slice(0, 4).flatMap((_, i) => [
      path.map((p) => p.terms[i]).join(''),
      path
        .slice(-2)
        .map((p) => p.terms[i])
        .join(''),
    ])
    return { place, combined }
  })
}
// code 为父级行政区代码，叶节点统一返回空列表。
export const childrenOf = (code: string) => children.get(code) ?? []
// key 是可发起预报查询的业务键，省级导航节点不参与匹配。
export const locationFor = (key: string) => byKey.get(key)
/**
 * 从上级递归拼出省市区路径。
 * @param place 当前目录节点，结果包含节点自身
 */
export function pathTo(place: Place): Place[] {
  const parent = places.get(place.parent)
  return parent ? [...pathTo(parent), place] : [place]
}
/**
 * 生成带上级城市的地点名，用于区分同名区县。
 * @param key 地点查询键，找不到时原样返回
 */
export function placeLabel(key: string) {
  const place = locationFor(key)
  if (!place) return key
  const parent = places.get(place.parent)
  return parent?.selectable ? parent.short + ' · ' + place.name : place.short
}
/**
 * 生成地图和提问示例使用的短名称。
 * @param key 城市或区县查询键
 */
export function localName(key: string) {
  const place = locationFor(key)
  if (!place) return key
  return places.get(place.parent)?.selectable ? place.name : place.short
}
/**
 * 按匹配程度返回最多 60 条地点。
 * @param raw 原始搜索词，可输入中文、拼音、首字母或区划代码
 */
export function searchPlaces(raw: string) {
  const q = raw
    .toLowerCase()
    .trim()
    .replace(/[\s·/]+/g, '')
    .replaceAll('ü', 'v')
  if (!q) return []
  // 分桶保留同一优先级内的目录顺序，合并后再限制展示数量。
  const ranked: Place[][] = [[], [], [], []]
  for (const { place, combined } of index) {
    const { terms } = place
    if (terms.includes(q)) ranked[0].push(place)
    else if (combined.includes(q)) ranked[1].push(place)
    else if (terms.some((t) => t.startsWith(q))) ranked[2].push(place)
    else if (terms.some((t) => t.includes(q)) || combined.some((t) => t.includes(q)))
      ranked[3].push(place)
  }
  return ranked.flat().slice(0, 60)
}
