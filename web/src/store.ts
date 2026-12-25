import { locationFor } from './places'
import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'
import { evaluate, forecastModels, type Model, type City, type Summary } from './api'
import { eventKey, expired } from './time'

export const useSky = defineStore('sky', () => {
  let stored: City = '苏州'
  try {
    stored = localStorage.getItem('st-city') as City
  } catch {
    /* Browser storage disabled */
  }
  const city = ref<City>(locationFor(stored) ? stored : '苏州')
  const now = ref(Date.now()),
    preferred = ref(0),
    busy = ref(false),
    showProgress = ref(false),
    error = ref(''),
    data = ref<Summary>()
  const notice = ref('')
  let timer: number
  function toast(message: string) {
    notice.value = message
    clearTimeout(timer)
    timer = window.setTimeout(() => (notice.value = ''), 3200)
  }
  // 保留快照原始下标，保证地图、云量和助手始终指向同一场。
  const source = ref<Model>(forecastModels[0])
  const events = computed(() =>
    (data.value?.snapshot.events.slice(0, 4) ?? []).map((event) => ({
      ...event,
      ...event.outlooks[source.value],
      forecast_model: source.value,
    })),
  )
  const available = computed(() =>
    events.value.flatMap((event, i) => (expired(event, now.value) ? [] : [i])),
  )
  const active = computed({
    get: () =>
      available.value.includes(preferred.value) ? preferred.value : (available.value[0] ?? -1),
    set: (index: number) => {
      preferred.value = index
    },
  })
  const selected = computed(() => events.value[active.value])
  watch(selected, (e) => {
    if (e)
      try {
        sessionStorage.setItem('st-active', eventKey(e))
      } catch {
        /* 本标签页无法保存场次 */
      }
  })
  const stage = ref(0),
    loadingCity = ref(city.value)
  let controller: AbortController | undefined
  function cancel() {
    controller?.abort()
    if (!data.value) error.value = '已取消评估。'
  }
  let serial = 0
  async function load(next: City = city.value, refresh = false) {
    const ticket = ++serial
    const previous = refresh ? selected.value : undefined
    controller?.abort()
    const task = (controller = new AbortController())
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
      const response = await evaluate(
        next,
        refresh,
        AbortSignal.any([task.signal, AbortSignal.timeout(22000)]),
        (n) => {
          if (ticket === serial) stage.value = n
        },
      )
      if (ticket !== serial || task.signal.aborted) return
      let previousKey = previous ? eventKey(previous) : ''
      if (!data.value && !previous)
        try {
          previousKey = sessionStorage.getItem('st-active') ?? ''
        } catch {
          /* 使用下一场 */
        }
      data.value = response
      city.value = next
      try {
        localStorage.setItem('st-city', next)
      } catch {
        toast('当前浏览器不允许保存偏好')
      }
      now.value = Date.now()
      preferred.value = events.value.findIndex((e) => eventKey(e) === previousKey)
      if (refresh)
        toast(
          {
            live: '已重新获取预报',
            cache: '暂无新数据，沿用当前预报',
            stale: '更新失败，保留上次预报',
            unavailable: '气象数据暂不可用',
          }[response.status],
        )
    } catch {
      if (ticket === serial && !task.signal.aborted) error.value = '预报加载失败，请检查网络后重试。'
    } finally {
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
    events,
    source,
    selected,
    load,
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
