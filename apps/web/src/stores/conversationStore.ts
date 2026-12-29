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
  const saveConflict = ref(false)
  let profileDirty = false
  const unsavedEdits = ref(new Set<number>())

  // 普通对话也会触发 storage。仅在偏好内容变化时更新引用，避免中断无关问答。
  function sync(event: StorageEvent) {
    if (event.key !== null && event.key !== key && event.key !== profileKey) return
    const next = readProfile()
    if (fields.some((field) => next[field] !== profile.value[field])) {
      profile.value = next
    }
    list.value = read()
    // 另一页已写入更新的数据，不能再用本页旧副本覆盖。
    if (temporary.value) saveConflict.value = true
    profileDirty = false
    temporary.value = false
    unsavedEdits.value.clear()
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
  // 偏好独立写入，避免大段聊天记录超出配额时，连删除偏好也被跳过。
  // 保存失败仍可在当前页使用。重试只重新写入本地数据，不重新请求模型。
  function persist() {
    saveConflict.value = false
    try {
      if (profileDirty) {
        if (Object.keys(profile.value).length)
          localStorage.setItem(profileKey, JSON.stringify(profile.value))
        else localStorage.removeItem(profileKey)
        profileDirty = false
      }
      if (list.value.length) localStorage.setItem(key, JSON.stringify(list.value))
      else localStorage.removeItem(key)
      temporary.value = false
      unsavedEdits.value.clear()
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
    list.value = without(id)
    persist()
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
    if (changed) {
      applyProfile(profile_patch)
      profileDirty = true
    }
    const id = eventKey(event)
    const previous = list.value.find((x) => eventKey(x.scene) === id)?.turns ?? []
    const before = list.value
    list.value = [
      {
        scene: { city, day, period, end },
        turns: [...previous.slice(-49), { ...turn, result, forecast_model: event.forecast_model }],
      },
      ...without(id),
    ].slice(0, 30)
    persist()
    // 追加回答可能超出配额。退回不含新回答的较小记录，优先让旧原话和摘要停止回传。
    if (temporary.value && result.reset_history && before.length && !profileDirty) {
      const last = [...previous]
        .reverse()
        .find((t) => t.snapshot === turn.snapshot && t.forecast_model === event.forecast_model)
      if (last) {
        last.result.reset_history = true
        last.result.memory = result.memory
      }
      try {
        localStorage.setItem(key, JSON.stringify(before))
      } catch {
        // 浏览器完全禁止写入时，保留未保存提示和本页重试入口。
      }
    }
    if (temporary.value && (changed || result.reset_history)) unsavedEdits.value.add(turn.at)
  }
  return { list, profile, temporary, saveConflict, unsavedEdits, persist, append, remove }
})
