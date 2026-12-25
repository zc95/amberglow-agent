import { ref } from 'vue'
import { getPlaces } from '../api'
import { initializePlaces } from '../utils/placeIndex'

/** 进入预报页时加载城市目录。返回页面状态和失败后可再次调用的加载方法。 */
export function usePlaces() {
  const state = ref<'loading' | 'ready' | 'error'>('loading')

  /** 首次进入与点击重试共用同一套加载流程。 */
  async function start() {
    state.value = 'loading'
    try {
      // 只有请求和索引构建都成功，才能让页面按业务 key 恢复已选区县。
      initializePlaces(await getPlaces())
      state.value = 'ready'
    } catch {
      // 保留用户的历史选择，等待手动重试，避免用默认城市覆盖它。
      state.value = 'error'
    }
  }

  void start()
  return { state, start }
}
