import { locationFor } from '../utils/placeIndex'
import { onScopeDispose, ref } from 'vue'
import { defineStore } from 'pinia'
import type { Forecast, ConversationTurn, Profile, ProfilePatch } from '../api'
import { eventKey } from '../utils/time'

const key = 'amberglow-conversations-v1'
const profileKey = 'amberglow-profile-v1'
const limits = { equipment: 60, experience: 30, preference: 60, habit: 60, response_style: 40 }
const fields = Object.keys(limits) as (keyof Profile)[]

// 本地数据也可能被修改，忽略未知或损坏的字段，避免影响正常提问。
function readProfile(): Profile {
  try {
    const data = JSON.parse(localStorage.getItem(profileKey) ?? '{}')
    const profile: Profile = {}
    for (const field of fields) {
      const value = data?.[field]
      if (typeof value === 'string' && value.trim() && Array.from(value).length <= limits[field])
        profile[field] = value.trim()
    }
    return profile
  } catch {
    return {}
  }
}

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
              (!t.result.citations ||
                (Array.isArray(t.result.citations) &&
                  t.result.citations.every(
                    (c) =>
                      Number.isInteger(c?.number) &&
                      typeof c.title === 'string' &&
                      typeof c.excerpt === 'string' &&
                      Array.isArray(c.urls) &&
                      c.urls.every((url: unknown) => typeof url === 'string'),
                  ))) &&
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
  const profile = ref<Profile>(readProfile())
  const temporary = ref(false)

  // 其他标签页也可能执行遗忘，重新读取两份记录，避免回传旧数据。
  function sync(event: StorageEvent) {
    if (event.key === null || event.key === key || event.key === profileKey) {
      list.value = read()
      profile.value = readProfile()
    }
  }
  window.addEventListener('storage', sync)
  onScopeDispose(() => window.removeEventListener('storage', sync))

  // 原话和回答里可能都出现过旧值。保留页面回看，切断每个快照、模式的旧历史。
  function applyProfile(patch: ProfilePatch) {
    const next = { ...profile.value }
    for (const field of fields) {
      const value = patch[field]
      if (value === undefined || value === next[field]) continue
      const old = next[field]
      if (value === null) delete next[field]
      else next[field] = value
      if (value !== null && !old) continue

      for (const { turns } of list.value) {
        for (const { result } of turns) {
          result.reset_history = true
          const facts = result.memory
          if (!facts) continue
          // 自由文本无法可靠地逐字删除。保留无关结构化条件和原聊天。
          delete facts.summary
          if (field === 'equipment' || field === 'experience' || field === 'preference') {
            if (value === null || facts[field] === old) delete facts[field]
          }
        }
      }
    }
    profile.value = next
  }
  // 先更新内存。隐私模式或配额不足时，本次页面会话仍可继续。
  /**
   * 将最新会话列表同步到浏览器存储。
   * @param value 按最近使用顺序排列的完整会话列表
   */
  function save(value: Conversation[], profileChanged = false) {
    list.value = value
    try {
      if (value.length) localStorage.setItem(key, JSON.stringify(value))
      else localStorage.removeItem(key)
      if (profileChanged) {
        if (Object.keys(profile.value).length)
          localStorage.setItem(profileKey, JSON.stringify(profile.value))
        else localStorage.removeItem(profileKey)
      }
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
    const { profile_patch, ...result } = turn.result
    const changed = !!profile_patch && Object.keys(profile_patch).length > 0
    if (changed) applyProfile(profile_patch)
    const id = eventKey(event)
    const previous = list.value.find((x) => eventKey(x.scene) === id)?.turns ?? []
    save(
      [
        {
          scene: { city, day, period, end },
          turns: [...previous.slice(-49), { ...turn, result, forecast_model: event.forecast_model }],
        },
        ...without(id),
      ].slice(0, 30),
      changed,
    )
  }
  return { list, profile, temporary, append, remove }
})
