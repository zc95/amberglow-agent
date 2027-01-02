import { test as base, expect, type APIRequestContext } from '@playwright/test'
// 自动化测试只用本地底图，避免每次 CI 向公共瓦片服务发请求。
const test = base.extend({
  page: async ({ page }, use) => {
    await page.route('https://tile.openstreetmap.org/**', (route) => route.abort())
    await use(page)
  },
})
export { test, expect }

// APIRequestContext 已经缓冲完整响应，按后端每条事件一行 JSON 的格式读取。
export async function readForecast(request: APIRequestContext) {
  const response = await request.get('/api/forecast/320500')
  expect(response.ok()).toBeTruthy()
  expect(response.headers()['content-type']).toContain('text/event-stream')
  for (const line of (await response.text()).split(/\r?\n/)) {
    if (!line.startsWith('data:')) continue
    const event = JSON.parse(line.slice(5))
    if (event.snapshot) return event
  }
  throw new Error('预报流缺少最终快照')
}
