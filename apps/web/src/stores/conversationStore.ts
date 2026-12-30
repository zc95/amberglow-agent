import { locationFor } from '../utils/placeIndex'
import { onScopeDispose, ref } from 'vue'
import { defineStore } from 'pinia'
import type { Forecast, ConversationTurn } from '../api'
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
    // 仅在读取历史时迁移旧版链接。外链沿用 AnswerSources 的 HTTPS 校验。
    for (const item of raw) {
      if (!Array.isArray(item?.turns)) continue
      for (const turn of item.turns) {
        const result = turn?.result
        if (!result || typeof result !== 'object' || !('card' in result)) continue
        const legacy = result.card
        delete result.card
        if (result.citations?.length || !Array.isArray(legacy?.sources)) continue
        result.citations = legacy.sources
          .filter(
            (link: { title?: unknown; url?: unknown }) =>
              typeof link?.title === 'string' &&
              typeof link.url === 'string' &&
              link.url.startsWith('https://') &&
              URL.canParse(link.url),
          )
          .map((link: { title: string; url: string }, index: number) => ({
            title: link.title,
            urls: [link.url],
            number: index + 1,
            excerpt: '',
            document_id: null,
            chunk_id: null,
            section_line: null,
            page_start: null,
            page_end: null,
          }))
      }
    }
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
              (!t.result.citations ||
                (Array.isArray(t.result.citations) &&
                  t.result.citations.every(
                    (c) =>
                      Number.isInteger(c?.number) &&
                      typeof c.title === 'string' &&
                      typeof c.excerpt === 'string' &&
                      Array.isArray(c.urls) &&
                      c.urls.every((url: unknown) => typeof url === 'string'),
                  ))),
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

  let removeLegacy = false
  function persist() {
    saveConflict.value = false
    try {
      if (removeLegacy) {
        localStorage.removeItem('amberglow-profile-v1')
        removeLegacy = false
      }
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
    removeLegacy = !id
    list.value = id ? without(id) : []
    persist()
  }
  // 同场最多保留 50 轮，最近使用的 30 场按更新时间排列。只用于本地回看。
  /**
   * 将完成的一轮问答追加到对应场次。
   * @param event 提供归组字段和预报模式的场次
   * @param turn 包含问题、答案和快照来源的一轮记录
   */
  function append(event: Forecast, turn: SavedTurn) {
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
