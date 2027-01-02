// 仅允许固定事件。随机标识每天轮换，后端按天关联预报、对话和交互，不发送聊天身份。
type Action =
  | 'visit'
  | 'city'
  | 'sunrise'
  | 'sunset'
  | 'GFS'
  | 'ECMWF'
  | 'map'
  | 'assistant'
  | 'example'
  | 'ask'
  | 'stop'
export let privacy: { tracking: boolean; archive: boolean } | undefined
const batch: Action[] = []
let timer: number | undefined
let session = ''
function browserKey() {
  const day = new Date(Date.now() + 8 * 3600000).toISOString().slice(0, 10)
  let saved = session
  try {
    saved = localStorage.getItem('ag-visit') || session
  } catch {
    /* 浏览器禁用存储 */
  }
  if (!saved.startsWith(day) || !/^[0-9a-f]{32}$/.test(saved.slice(10))) {
    saved =
      day +
      Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) =>
        b.toString(16).padStart(2, '0'),
      ).join('')
    session = saved
    try {
      localStorage.setItem('ag-visit', saved)
    } catch {
      /* 仅在当前页面去重 */
    }
  }
  return saved.slice(10)
}
export function visitHeaders(): Record<string, string> {
  if (!privacy?.tracking) return {}
  try {
    return { 'X-AG-Visit': browserKey() }
  } catch {
    return {}
  }
}
function flush() {
  window.clearTimeout(timer)
  timer = undefined
  if (!batch.length) return
  const events = batch.splice(0, 20)
  try {
    void fetch('/api/events', {
      method: 'POST',
      credentials: 'omit',
      keepalive: true,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ events, browser: browserKey() }),
    }).catch(() => {})
  } catch {
    /* 埋点异常不打断交互 */
  }
}
export function track(action: Action) {
  if (!privacy?.tracking || typeof window === 'undefined') return
  batch.push(action)
  if (action === 'visit' || action === 'ask' || batch.length >= 20) flush()
  else timer ??= window.setTimeout(flush, 1500)
}
export async function startTracking() {
  // 首次访问先读取同源开关。接口缺失、失败或旧版服务均默认不采集。
  const controller = new AbortController()
  const timer = window.setTimeout(() => controller.abort(), 1200)
  try {
    const res = await fetch('/api/privacy', {
      cache: 'no-store',
      credentials: 'omit',
      signal: controller.signal,
    })
    if (!res.ok) return
    const data = await res.json()
    if (typeof data?.tracking !== 'boolean' || typeof data.archive !== 'boolean') return
    privacy = { tracking: data.tracking, archive: data.tracking && data.archive }
    if (!privacy.tracking) {
      localStorage.removeItem('ag-visit')
      return
    }
  } catch {
    return
  } finally {
    window.clearTimeout(timer)
  }
  track('visit')
  window.addEventListener('pagehide', flush)
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) flush()
  })
}
