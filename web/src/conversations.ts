import { locationFor } from './places'
import { ref } from 'vue'
import { defineStore } from 'pinia'
import { type Forecast, type ConversationTurn } from './api'
import { eventKey } from './time'

const key = 'st-conversations-v1'
export interface SavedTurn extends ConversationTurn {
  forecast_model?: Forecast['forecast_model']
  snapshot: string
  fetched: string
  at: number
}
export interface Conversation {
  scene: Pick<Forecast, 'city' | 'day' | 'period' | 'end'>
  turns: SavedTurn[]
}
function read(): Conversation[] {
  try {
    const raw = JSON.parse(localStorage.getItem(key) ?? '[]')
    if (!Array.isArray(raw)) return []
    return raw
      .filter(
        (item: Conversation) =>
          locationFor(item?.scene?.city) &&
          typeof item.scene.day === 'string' &&
          ['morning', 'evening'].includes(item.scene.period) &&
          Array.isArray(item.turns) &&
          item.turns.length &&
          item.turns.every(
            (t) =>
              typeof t?.question === 'string' &&
              typeof t.fetched === 'string' &&
              Array.isArray(t.result?.answer) &&
              Array.isArray(t.result.trace) &&
              (!t.result.card || Array.isArray(t.result.card.sources)),
          ),
      )
      .slice(0, 30)
  } catch {
    return []
  }
}
export const useConversations = defineStore('conversations', () => {
  const list = ref(read())
  const temporary = ref(false)
  function save(value: Conversation[]) {
    list.value = value
    try {
      if (value.length) localStorage.setItem(key, JSON.stringify(value))
      else localStorage.removeItem(key)
      temporary.value = false
    } catch {
      temporary.value = true
    }
  }
  function without(id: string) {
    return list.value.filter((x) => eventKey(x.scene) !== id)
  }
  function remove(id: string) {
    save(without(id))
  }
  function append(event: Forecast, turn: SavedTurn) {
    const { city, day, period, end } = event
    const id = eventKey(event)
    const previous = list.value.find((x) => eventKey(x.scene) === id)?.turns ?? []
    save(
      [
        {
          scene: { city, day, period, end },
          turns: [...previous.slice(-49), { ...turn, forecast_model: event.forecast_model }],
        },
        ...without(id),
      ].slice(0, 30),
    )
  }
  return { list, temporary, append, remove }
})
