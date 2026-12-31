import { onMounted, onUnmounted, watchEffect } from 'vue'
import { useForecastStore } from '../stores/forecastStore'

// 计时器随预报页挂载，其他路由无需加载预报。后台标签页恢复时重新判断场次。
/** 管理当前页面的预报加载和时间监听，返回共享的预报状态。 */
export function useForecastPage() {
  const sky = useForecastStore()
  /** 更新当前时间，仅在跨日或回退到期且没有进行中的请求或错误时重新加载。 */
  function syncClock() {
    sky.now = Date.now()
    if (!sky.busy && !sky.error && sky.snapshotExpired) sky.load()
  }
  // 按场次结束、回退到期或北京时间跨日唤醒，无需轮询预报接口。
  watchEffect((cleanup) => {
    const first = sky.events[sky.available[0]]
    if (!first) return
    const midnight = Date.parse(sky.today + 'T00:00:00+08:00') + 86400000
    // 到期只刷新一次。请求失败时等待用户重试，避免重复唤醒。
    const deadline = Math.min(
      Date.parse(first.end),
      midnight,
      sky.fallbackExpired ? Infinity : sky.staleDeadline,
    )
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
