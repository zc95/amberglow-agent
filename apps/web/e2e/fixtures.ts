import { test as base, expect } from '@playwright/test'
// 自动化测试只用本地底图，避免每次 CI 向公共瓦片服务发请求。
const test = base.extend({
  page: async ({ page }, use) => {
    await page.route('https://tile.openstreetmap.org/**', (route) => route.abort())
    await use(page)
  },
})
export { test, expect }
