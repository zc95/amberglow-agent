import { locationFor } from '../utils/placeIndex'
import { ref } from 'vue'
import { defineStore } from 'pinia'
import { type Forecast, type ConversationTurn } from '../api'
import { eventKey } from '../utils/time'

const key = 'amberglow-conversations-v1'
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
// 本地记录可能来自旧版页面。只恢复地点仍有效且可安全渲染的对话。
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
export const useConversationStore = defineStore('conversations', () => {
  const list = ref(read())
  const temporary = ref(false)
  // 先更新内存。隐私模式或配额不足时，本次页面会话仍可继续。
  /**
   * 将最新会话列表同步到浏览器存储。
   * @param value 按最近使用顺序排列的完整会话列表
   */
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
  function remove(id: string) {
    save(without(id))
  }
  // 同场最多保留 50 轮，最近使用的 30 场按更新时间排列。发送给助手的历史还有更小的上限。
  /**
   * 将完成的一轮问答追加到对应场次。
   * @param event 提供归组字段和预报模式的场次
   * @param turn 包含问题、答案和快照来源的一轮记录
   */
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
