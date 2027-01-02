import { locationFor } from '../utils/placeIndex'
import { onScopeDispose, ref } from 'vue'
import { defineStore } from 'pinia'
import { forecastModels, type Forecast, type ConversationTurn, type Model } from '../api'
import { eventKey } from '../utils/time'

const key = 'amberglow-conversations-v1'
export interface SavedTurn extends ConversationTurn {
  forecast_model: Model
  snapshot: string
  fetched: string
  at: number
}
export interface Conversation {
  scene: Pick<Forecast, 'city' | 'day' | 'period' | 'end'>
  turns: SavedTurn[]
}
// 浏览器记录只用于回看。逐轮校验，单条内容损坏时仍可查看其余有效问答。
function validTurn(t: SavedTurn) {
  return (
    typeof t?.question === 'string' &&
    forecastModels.includes(t.forecast_model) &&
    typeof t.snapshot === 'string' &&
    typeof t.fetched === 'string' &&
    Number.isFinite(t.at) &&
    Array.isArray(t.result?.answer) &&
    t.result.answer.every((line) => typeof line === 'string') &&
    Array.isArray(t.result.trace) &&
    (t.result.citations === undefined ||
      (Array.isArray(t.result.citations) &&
        t.result.citations.every(
          (c) =>
            Number.isInteger(c?.number) &&
            Number.isInteger(c.document_id) &&
            Number.isInteger(c.chunk_id) &&
            typeof c.title === 'string' &&
            typeof c.excerpt === 'string' &&
            Array.isArray(c.urls) &&
            c.urls.every((url: unknown) => typeof url === 'string'),
        )))
  )
}
function read(): Conversation[] {
  try {
    const raw = JSON.parse(localStorage.getItem(key) ?? '[]')
    if (!Array.isArray(raw)) return []
    const conversations: Conversation[] = []
    for (const item of raw) {
      const scene = item?.scene
      if (
        !locationFor(scene?.city) ||
        typeof scene.day !== 'string' ||
        !['morning', 'evening'].includes(scene.period) ||
        !Array.isArray(item.turns)
      )
        continue
      const turns = item.turns.filter(validTurn)
      if (turns.length) conversations.push({ scene, turns })
      if (conversations.length === 30) break
    }
    return conversations
  } catch {
    return []
  }
}
export const useConversationStore = defineStore('conversations', () => {
  const list = ref(read())
  const temporary = ref(false)
  const saveConflict = ref(false)
  const revision = ref(0)
  function sync(event: StorageEvent) {
    if (event.key !== null && event.key !== key) return
    revision.value++
    list.value = read()
    // 另一页已写入更新的数据，不能再用本页旧副本覆盖。
    if (temporary.value) saveConflict.value = true

    temporary.value = false
  }
  window.addEventListener('storage', sync)
  onScopeDispose(() => window.removeEventListener('storage', sync))

  function persist() {
    saveConflict.value = false
    try {
      if (list.value.length) localStorage.setItem(key, JSON.stringify(list.value))
      else localStorage.removeItem(key)
      temporary.value = false
    } catch {
      temporary.value = true
    }
  }
  /**
   * 生成排除指定场次的新列表，不写入存储。
   * @param id 由城市、日期、早晚拼出的场次键
   */
  function without(id: string) {
    return list.value.filter((x) => eventKey(x.scene) !== id)
  }
  /**
   * 移除一场的全部问答并保存。
   * @param id 场次键，与预报快照标识不同
   */
  function remove(id?: string) {
    list.value = id ? without(id) : []
    persist()
  }
  // 同场最多保留 50 轮，最近使用的 30 场按更新时间排列。只用于本地回看。
  /**
   * 将完成的一轮问答追加到对应场次。
   * @param event 提供归组字段和预报模式的场次
   * @param turn 包含问题、答案和快照来源的一轮记录
   */
  function append(event: Forecast & { forecast_model: Model }, turn: Omit<SavedTurn, 'forecast_model'>) {
    const { city, day, period, end } = event
    const id = eventKey(event)
    const previous = list.value.find((x) => eventKey(x.scene) === id)?.turns ?? []

    list.value = [
      {
        scene: { city, day, period, end },
        turns: [...previous.slice(-49), { ...turn, forecast_model: event.forecast_model }],
      },
      ...without(id),
    ].slice(0, 30)
    persist()
  }
  return { list, revision, temporary, saveConflict, persist, append, remove }
})
