import { messages } from '../src/api/http'
import { test as base, expect, type APIRequestContext } from '@playwright/test'
// 自动化测试只用本地底图，避免每次 CI 向公共瓦片服务发请求。
const test = base.extend({
  page: async ({ page }, use) => {
    await page.route('https://tile.openstreetmap.org/**', (route) => route.abort())
    await use(page)
  },
})
export { test, expect }

// 复用页面的 SSE 解析逻辑，取得预报快照后再构造各场景的测试数据。
export async function readForecast(request: APIRequestContext) {
  const response = await request.get('/api/forecast/苏州')
  expect(response.ok()).toBeTruthy()
  expect(response.headers()['content-type']).toContain('text/event-stream')
  for await (const event of messages(new Response(await response.text()))) {
    if (event.snapshot) return event
  }
  throw new Error('预报流缺少最终快照')
}
