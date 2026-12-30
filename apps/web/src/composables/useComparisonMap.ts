import { inject, provide, shallowRef, watch, type InjectionKey } from 'vue'
import type { Comparison } from '../components/assistant/cards'
import type { Forecast, Model } from '../types/api'
import { locationFor } from '../utils/placeIndex'
import type { Geo } from '../utils/map/regionGrid'

interface Scene {
  event: Forecast
  snapshot: string
  source: Model
}

const key: InjectionKey<ReturnType<typeof provideComparisonMap>> = Symbol('comparisonMap')

// 每个仪表盘只展示一张卡片的标注。视野和选点都留在 Leaflet，不写入预报或聊天记录。
export function provideComparisonMap(scene: () => Scene) {
  function matches(card: Comparison, snapshot: string) {
    const current = scene()
    return (
      !!snapshot &&
      snapshot === current.snapshot &&
      card.day === current.event.day &&
      card.period === current.event.period &&
      card.forecast_model === current.source
    )
  }

  function selection(card: Comparison, focus?: string) {
    const places = card.readings.map((row) => {
      const place = locationFor(row.key)!
      const position: Geo = [place.lat, place.lon]
      return { ...row, position }
    })
    return { card, places, focus }
  }
  const active = shallowRef<ReturnType<typeof selection>>()
  function show(card: Comparison, snapshot: string, focus?: string) {
    if (matches(card, snapshot)) active.value = selection(card, focus)
  }
  function focusPlace(focus?: string) {
    if (active.value) active.value = { ...active.value, focus }
  }
  function clear() {
    active.value = undefined
  }
  watch(() => {
    const { event, snapshot, source } = scene()
    return [snapshot, event.city, event.day, event.period, source].join('|')
  }, clear)

  const link = { active, matches, show, focusPlace, clear }
  provide(key, link)
  return link
}

export function useComparisonMap() {
  return inject(key)!
}
