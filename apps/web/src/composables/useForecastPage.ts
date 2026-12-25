import { onMounted, onUnmounted, watchEffect } from 'vue'
import { useForecastStore } from '../stores/forecastStore'
import { dateCN } from '../utils/time'

// 计时器随预报页挂载，其他路由无需加载预报。后台标签页恢复时重新判断场次。
/** 管理当前页面的预报加载和时间监听，返回共享的预报状态。 */
export function useForecastPage() {
  const sky = useForecastStore()
  /** 更新当前时间，仅在日期变化且没有进行中的请求或错误时重新加载。 */
  function syncClock() {
    sky.now = Date.now()
    const first = sky.events[0]
    if (!sky.busy && !sky.error && first && dateCN(sky.now) !== first.day) sky.load()
  }
  // 仅在最近场次结束或北京时间跨日时唤醒，无需轮询预报接口。
  watchEffect((cleanup) => {
    const first = sky.events[sky.available[0]]
    if (!first) return
    const midnight = Date.parse(dateCN(sky.now) + 'T00:00:00+08:00') + 86400000
    // 取当前最近一场的结束时间和次日零点中较早的一个，跨日后需要重新检查日期。
    const deadline = Math.min(Date.parse(first.end), midnight)
    const timer = window.setTimeout(syncClock, Math.max(0, deadline - Date.now()))
    // 场次或数据发生变化时销毁上次定时器，避免旧回调重复触发。
    cleanup(() => window.clearTimeout(timer))
  })

  onMounted(() => {
    sky.load()
    document.addEventListener('visibilitychange', syncClock)
  })
  // 离开预报页后移除文档级监听并中止尚未完成的请求。
  onUnmounted(() => {
    document.removeEventListener('visibilitychange', syncClock)
    sky.cancel()
  })
  return sky
}
