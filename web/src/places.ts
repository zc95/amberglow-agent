import records from '../../data/places.json'

const legacy: Record<string, string> = { 320500: '苏州', 310000: '上海', 330100: '杭州' }
const direct = new Set(['110000', '120000', '310000', '500000', '810000', '820000'])
export interface Place {
  code: string
  key: string
  parent: string
  name: string
  short: string
  lat: number
  lon: number
  selectable: boolean
  terms: string[]
}
export const places = new Map<string, Place>()
const byKey = new Map<string, Place>()
const children = new Map<string, Place[]>()
const suffixes: Record<string, string> = { 市: 'shi', 区: 'qu', 县: 'xian', 旗: 'qi' }
for (const [code, parent, name, short, syllables, lat, lon] of records as [
  string,
  string,
  string,
  string,
  string,
  number,
  number,
][]) {
  const key = legacy[code] ?? code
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
    selectable: !!parent || direct.has(code),
    terms,
  }
  places.set(code, place)
  if (place.selectable) byKey.set(key, place)
  const list = children.get(parent) ?? []
  list.push(place)
  children.set(parent, list)
}
export const childrenOf = (code: string) => children.get(code) ?? []
export const locationFor = (key: string) => byKey.get(key)
export function pathTo(place: Place): Place[] {
  const parent = places.get(place.parent)
  return parent ? [...pathTo(parent), place] : [place]
}
export function placeLabel(key: string) {
  const place = locationFor(key)
  if (!place) return key
  const parent = places.get(place.parent)
  return parent?.selectable ? parent.short + ' · ' + place.name : place.short
}
export function localName(key: string) {
  const place = locationFor(key)
  if (!place) return key
  return places.get(place.parent)?.selectable ? place.name : place.short
}
const index = Array.from(places.values(), (place) => {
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
export function searchPlaces(raw: string) {
  const q = raw
    .toLowerCase()
    .trim()
    .replace(/[\s·/]+/g, '')
    .replaceAll('ü', 'v')
  if (!q) return []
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
