import { locationFor } from '../utils/placeIndex'
import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'
import {
  evaluate,
  forecastModels,
  type Model,
  type City,
  type ForecastTarget,
  type Summary,
} from '../api'
import { dateCN, eventKey, expired } from '../utils/time'

// 只对回退来源使用服务端给出的最早截止时间，缺失或无效时停止使用旧数据。
function fallbackDeadline(snapshot: Summary['snapshot']) {
  if (!snapshot.stale_sources.length) return Infinity
  const deadline = Date.parse(snapshot.stale_until ?? '')
  return Number.isFinite(deadline) ? deadline : 0
}

export const useForecastStore = defineStore('sky', () => {
  const defaultCity = '320500'
  let stored: City = defaultCity
  try {
    stored = localStorage.getItem('amberglow-city') ?? defaultCity
  } catch {
    /* Browser storage disabled */
  }
  const city = ref<City>(locationFor(stored) ? stored : defaultCity)
  // preferred 保存用户选择的原始场次下标，busy 与 showProgress 分离以支持延迟弹窗。
  const now = ref(Date.now()),
    preferred = ref(0),
    busy = ref(false),
    showProgress = ref(false),
    error = ref(''),
    data = ref<Summary>()
  const today = computed(() => dateCN(now.value))
  const staleDeadline = computed(() => (data.value ? fallbackDeadline(data.value.snapshot) : Infinity))
  const fallbackExpired = computed(() => now.value >= staleDeadline.value)
  const snapshotExpired = computed(
    () => fallbackExpired.value || (!!data.value && data.value.snapshot.events[0]?.day !== today.value),
  )
  const notice = ref('')
  let timer: number
  /**
   * 展示一条短提示，新提示会重新计时。
   * @param message 显示给用户的文本
   */
  function toast(message: string) {
    notice.value = message
    clearTimeout(timer)
    timer = window.setTimeout(() => (notice.value = ''), 3200)
  }
  // 保留快照原始下标，保证地图、云量和助手始终指向同一场。
  const source = ref<Model>(forecastModels[0])
  // 首页只展示今明两天。切换模式时叠加对应的评级与建议，保留快照中的双模式原始值。
  const events = computed(() =>
    (data.value?.snapshot.events ?? []).map((event) => ({
      ...event,
      ...event.outlooks[source.value],
      forecast_model: source.value,
    })),
  )
  // 只筛选下标，保留原数组以便和区域地图的场次一一对应。
  const available = computed(() =>
    events.value.flatMap((event, i) => (expired(event, now.value) ? [] : [i])),
  )
  // 保留用户偏好，读取时再检查是否过期。没有可用场次时用 -1 让 selected 返回 undefined。
  const active = computed({
    get: () =>
      available.value.includes(preferred.value) ? preferred.value : (available.value[0] ?? -1),
    set: (index: number) => {
      preferred.value = index
    },
  })
  const selected = computed(() => events.value[active.value])
  // 标签页内保存场次键，重新打开页面时再按日期恢复，避免跨日错位。
  watch(selected, (e) => {
    if (e)
      try {
        sessionStorage.setItem('amberglow-active', eventKey(e))
      } catch {
        /* 本标签页无法保存场次 */
      }
  })
  const stage = ref(0),
    loadingCity = ref(city.value)
  let controller: AbortController | undefined
  /** 中断当前评估，已有预报仍可继续查看。 */
  function cancel() {
    controller?.abort()
    if (!data.value) error.value = '已取消评估。'
  }
  // 取消请求与响应返回可能同时发生。只有最新序号可以提交结果或结束加载状态。
  let serial = 0
  // 同城和跨城使用相同校验。先确认整组选择都可用，再一次提交给页面。
  function targetIndex(summary: Summary, target: ForecastTarget) {
    const { snapshot, status } = summary
    const time = Date.now()
    if (
      status === 'unavailable' ||
      time >= fallbackDeadline(snapshot) ||
      snapshot.city !== target.city ||
      snapshot.events[0]?.day !== dateCN(time) ||
      Date.parse(target.end) <= time
    )
      return -1
    return snapshot.events.findIndex(
      (event) =>
        event.day === target.day &&
        event.period === target.period &&
        event.city === target.city &&
        Date.parse(event.end) > time &&
        !!event.outlooks[target.forecast_model],
    )
  }

  async function switchForecast(target: ForecastTarget) {
    if (busy.value || Date.parse(target.end) <= Date.now()) return false
    if (target.city !== city.value) return load(target.city, false, target)
    const index = data.value ? targetIndex(data.value, target) : -1
    if (index < 0) return false
    preferred.value = index
    source.value = target.forecast_model
    now.value = Date.now()
    return true
  }

  /**
   * 加载预报并防止旧请求覆盖新选择。
   * @param next 目标地点查询键，默认沿用当前城市
   * @param refresh 手动刷新时传 true，完成后提示更新状态
   * @param target 助手确认的完整目标，无法切到指定场次时保留原页面
   */
  async function load(next: City = city.value, refresh = false, target?: ForecastTarget) {
    // 先递增请求编号再取消旧请求，旧请求的 finally 就不会清掉新请求的忙碌状态。
    const ticket = ++serial
    controller?.abort()
    const task = (controller = new AbortController())
    // 等待跨城结果期间，手动切换模式或场次会撤销助手的请求。
    const stopWatching = target
      ? watch([active, source], () => task.abort(), { flush: 'sync' })
      : undefined
    stage.value = 1
    loadingCity.value = next
    busy.value = true
    showProgress.value = false
    // 快速返回时不挂载进度弹窗，也不延迟结果。旧请求不能打开新请求的弹窗。
    const progressTimer = window.setTimeout(() => {
      if (ticket === serial && !task.signal.aborted) showProgress.value = true
    }, 350)
    error.value = ''
    try {
      // 首次请求和一次到达时已过期的补查共用取消信号、超时和请求编号。
      const signal = AbortSignal.any([task.signal, AbortSignal.timeout(22000)])
      const fetchForecast = () =>
        evaluate(next, signal, (n) => {
          if (ticket === serial) stage.value = n
        })
      let response = await fetchForecast()
      if (ticket !== serial || task.signal.aborted) return false
      if (Date.now() >= fallbackDeadline(response.snapshot)) {
        response = await fetchForecast()
        if (ticket !== serial || task.signal.aborted) return false
        if (Date.now() >= fallbackDeadline(response.snapshot)) {
          if (!target) error.value = '预报已过期，请重新加载。'
          return false
        }
      }
      stopWatching?.()
      const index = target ? targetIndex(response, target) : -1
      if (target && index < 0) return false
      // 保留当前场次的日期和早晚，用目标地点生成新键。当地已结束的场次由 active 自动跳过。
      const previous = selected.value
      let previousKey = previous
        ? eventKey({ city: next, day: previous.day, period: previous.period })
        : ''
      if (!data.value && !previous)
        try {
          previousKey = sessionStorage.getItem('amberglow-active') ?? ''
        } catch {
          /* 使用下一场 */
        }
      // 拿到完整快照再切换城市，加载失败时旧数据仍对应原来的地点。
      data.value = response
      city.value = next
      try {
        localStorage.setItem('amberglow-city', next)
      } catch {
        toast('当前浏览器不允许保存偏好')
      }
      now.value = Date.now()
      preferred.value = target ? index : events.value.findIndex((e) => eventKey(e) === previousKey)
      if (target) source.value = target.forecast_model
      if (refresh)
        toast(
          {
            live: '已重新获取预报',
            cache: '暂无新数据，沿用当前预报',
            stale: '部分数据更新失败，已沿用对应的旧数据',
            unavailable: '云量暂不可用',
          }[response.status],
        )
      return true
    } catch {
      if (!target && ticket === serial && !task.signal.aborted)
        error.value = '预报加载失败，请检查网络后重试。'
      return false
    } finally {
      stopWatching?.()
      window.clearTimeout(progressTimer)
      if (ticket === serial) {
        busy.value = false
        showProgress.value = false
      }
    }
  }
  return {
    city,
    data,
    active,
    available,
    now,
    today,
    staleDeadline,
    fallbackExpired,
    snapshotExpired,
    events,
    source,
    selected,
    load,
    switchForecast,
    busy,
    showProgress,
    stage,
    loadingCity,
    cancel,
    error,
    toast,
    notice,
  }
})
