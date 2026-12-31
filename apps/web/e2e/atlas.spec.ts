import type { Page } from '@playwright/test'
import { test, expect, readForecast } from './fixtures'

test.use({ hasTouch: true, isMobile: true, viewport: { width: 390, height: 844 } })
// 对卡片和地图发送相同的双指手势，分别检查页面缩放和地图自身的缩放。
async function pinch(page: Page, center: { x: number; y: number }) {
  const session = await page.context().newCDPSession(page)
  const points = (r: number) =>
    [-1, 1].map((n, id) => ({ id: id + 1, x: center.x + r * n, y: center.y }))
  await session.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: points(32) })
  for (const r of [44, 56, 64, 72])
    await session.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: points(r) })
  await session.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  await session.detach()
}

test('移动端预报卡片双指操作不放大页面', async ({ page }) => {
  await page.goto('/')
  const hero = page.locator('.hero')
  await expect(hero).toBeVisible()
  const box = (await hero.boundingBox())!
  await pinch(page, { x: box.x + box.width / 2, y: box.y + box.height / 2 })
  expect(await page.evaluate(() => window.visualViewport?.scale)).toBe(1)
  expect(
    await page.evaluate(() => document.dispatchEvent(new Event('gesturestart', { cancelable: true }))),
  ).toBe(false)
})

test('地图双指放大，移动查看后回到原点，隐藏图层时保留底图', async ({ page }) => {
  // 即使其他用例已经预热，也覆盖冷启动后补采的路径。
  await page.route('**/api/maps/*?preview=true', async (route) => {
    const response = await route.fetch()
    await route.fulfill({ response, json: { ...(await response.json()), preview: true } })
  })
  const requests: string[] = []
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('request', (r) => {
    if (r.url().includes('/api/maps/')) requests.push(r.url())
  })
  await page.goto('/')
  const atlas = page.locator('.forecast-atlas')
  const map = atlas.locator('.map-host')
  await atlas.locator('.viewport').evaluate((el) => el.scrollIntoView({ block: 'center' }))
  await expect(map).toBeVisible()
  await expect(atlas.locator('.timestamp')).toContainText('GFS')
  await expect(atlas.locator('.leaflet-tile-container').first()).toBeAttached()
  const box = (await map.boundingBox())!
  const center = { x: box.x + box.width / 2, y: box.y + box.height / 2 }
  const at = async () => {
    await page.touchscreen.tap(center.x + 70, center.y)
    return await atlas.locator('output').innerText()
  }
  const original = await at()
  await page.touchscreen.tap(center.x, center.y)
  await page.touchscreen.tap(center.x, center.y)
  expect(await at()).toEqual(original)
  expect(await page.evaluate(() => window.visualViewport?.scale)).toBe(1)
  await pinch(page, center)
  expect(await page.evaluate(() => window.visualViewport?.scale)).toBe(1)
  const later = await at()
  expect(later).not.toEqual(original)
  const overlay = atlas.getByRole('button', { name: '显示气象图层' })
  await overlay.click()
  await expect(atlas.locator('.timestamp')).toContainText('底图')
  await expect(atlas.locator('output')).toHaveText(/^机位 · 日[出落] [0-9.]+°$/)
  await overlay.click()
  await atlas.getByRole('button', { name: '回到所选城市' }).click()
  expect(await at()).toEqual(original)
  expect(requests.filter((url) => url.includes('/maps/base/'))).toHaveLength(1)
  const preview = requests.filter((url) => url.endsWith('?preview=true'))
  expect(preview).toHaveLength(1)
  await expect.poll(() => requests.filter((url) => url === preview[0].split('?')[0]).length).toBe(1)
  expect(requests).toHaveLength(3)
  expect(errors).toEqual([])
})

test('命中完整区域缓存时不再发起第二次补采', async ({ page, request }) => {
  const { snapshot } = await readForecast(request)
  const path = '/api/maps/' + snapshot.id
  expect((await (await request.get(path)).json()).preview).toBe(false)
  const calls: string[] = []
  page.on('request', (r) => {
    const url = new URL(r.url())
    if (url.pathname === path) calls.push(url.search)
  })
  await page.goto('/')
  await page.locator('.forecast-atlas .viewport').scrollIntoViewIfNeeded()
  await expect(page.locator('.forecast-atlas .timestamp')).toContainText('GFS')
  await page.waitForTimeout(1300)
  expect(calls).toEqual(['?preview=true'])
})

test('地图上单指滑动可滚动页面，吸顶场次切换同步更新地图和预报', async ({ page }) => {
  await page.goto('/')
  const atlas = page.locator('.forecast-atlas')
  await atlas.locator('.viewport').evaluate((el) => el.scrollIntoView({ block: 'center' }))
  await expect(atlas.locator('.timestamp')).toContainText('GFS')
  const before = await page.evaluate(() => window.scrollY)
  const box = (await atlas.locator('.map-host').boundingBox())!
  const x = box.x + box.width / 2
  const y = box.y + box.height / 2
  const session = await page.context().newCDPSession(page)
  await session.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] })
  for (const delta of [20, 40, 60, 80]) {
    await session.send('Input.dispatchTouchEvent', {
      type: 'touchMove',
      touchPoints: [{ x, y: y - delta }],
    })
  }
  // 在松手之前监听，避免错过没有惯性时立即触发的 scrollend。
  // 页面刚开始移动时就点按钮，Chromium 可能只停止惯性滚动，不派发 click。
  const scroll = await page.evaluateHandle(() => ({
    ended: new Promise<void>((resolve) => {
      document.addEventListener('scrollend', () => resolve(), { once: true })
    }),
  }))
  await session.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(before + 25)
  await scroll.evaluate(({ ended }) => ended)
  await scroll.dispose()
  await session.detach()
  await expect(page.locator('.slots')).toBeInViewport({ ratio: 1 })
  const tomorrow = page.getByRole('button', { name: '明晚', exact: true })
  await tomorrow.tap()
  await expect(tomorrow).toHaveAttribute('aria-pressed', 'true')
  await expect(page.locator('h1')).toContainText('明日晚霞')
  await expect(atlas.getByRole('button', { name: /日落方向/ })).toBeVisible()
})

test('模式切换同步四场指数、主卡建议、说明和助手请求', async ({ page, request }) => {
  const report = await readForecast(request)
  await page.clock.setFixedTime(new Date(Date.parse(report.snapshot.events[0].end) - 60000))
  for (const scene of report.snapshot.events) {
    scene.aod = scene.period === 'morning' ? 0.29 : 0.3
    scene.surface.visibility_m = 12300
    scene.models.GFS.low = 12
    scene.models.ECMWF.low = 72
    Object.assign(scene.outlooks.GFS, {
      vividness_index: 0.008,
      vividness: '微微烧',
      vividness_short: '微微烧',
      shooting: { label: '条件不佳', summary: '中高云偏少。' },
    })
    Object.assign(scene.outlooks.ECMWF, {
      vividness_index: 0.862,
      vividness: '大烧',
      vividness_short: '大烧',
      shooting: { label: '值得期待', summary: '低云少，中高云有利于显色。' },
    })
  }
  await page.route('**/api/forecast/**', (route) =>
    route.fulfill({
      contentType: 'text/event-stream',
      body: 'data: ' + JSON.stringify(report) + '\n\n',
    }),
  )
  await page.goto('/')
  await page.getByRole('button', { name: '明早' }).click()
  await expect(page.locator('.uncertain')).toContainText('GFS 12%、ECMWF 72%')
  const scores = page.locator('.slots small')
  await expect(scores).toHaveText(Array(4).fill('3微微烧'))
  const metrics = page.locator('.hero .metrics strong')
  await expect(metrics.first()).toHaveCSS('color', 'rgb(40, 40, 48)')
  await expect(metrics.nth(1)).toHaveCSS('color', 'rgb(0, 168, 121)')
  await expect(metrics.last()).toHaveCSS('color', 'rgb(40, 40, 48)')
  await page.getByRole('button', { name: '明晚' }).click()
  await expect(metrics.nth(1)).toHaveCSS('color', 'rgb(40, 40, 48)')
  await page.getByRole('button', { name: '明早' }).click()
  const sight = page.locator('.hero .metrics strong').last()
  await expect(sight).toHaveText('12.3 km')
  await expect(page.locator('.hero .badge')).toContainText('条件不佳')
  await page.getByRole('button', { name: 'ECMWF', exact: true }).click()
  await expect(scores).toHaveText(Array(4).fill('73大烧'))
  await expect(metrics.first()).toHaveCSS('color', 'rgb(229, 28, 116)')
  await expect(sight).toHaveText('12.3 km')
  await expect(page.locator('.hero .badge')).toContainText('值得期待')
  await expect(page.locator('.hero .reason')).toContainText('低云少')
  await expect(page.locator('.hero .metrics')).toContainText('大烧')
  await page.getByRole('button', { name: '火烧云指数说明' }).click()
  await expect(page.locator('dialog h3 strong')).toHaveText('73')
  await page.getByText('了解计算方法').click()
  await expect(page.locator('dialog .comparison')).toHaveText('GFS 3 · ECMWF 73')
  await page.getByRole('button', { name: '关闭' }).click()
  await expect(page.locator('dialog')).toHaveCount(0)
  await page.route('**/api/chat', (route) => route.abort())
  const post = page.waitForRequest((r) => r.url().endsWith('/api/chat'))
  const ask = page.getByLabel('询问拍摄助手')
  await ask.fill('本场如何？')
  await page.getByRole('button', { name: '发送问题' }).click()
  expect((await post).postDataJSON().forecast_model).toBe('ECMWF')
})

test('临时机位跟随朝晚霞，越界保留原点，主卡不受影响', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 844 })
  await page.goto('/')
  await page.getByRole('button', { name: '明晚', exact: true }).click()
  const map = page.locator('.map-host')
  await map.scrollIntoViewIfNeeded()
  const hero = page.locator('.hero')
  const before = await hero.innerText()
  await map.click({ position: { x: 300, y: 130 } })
  const reading = page.locator('.atlas output')
  await expect(reading).toContainText('火烧云指数')
  const first = await reading.innerText()
  expect(first).toContain('日落')
  await map.click({ position: { x: 300, y: 225 } })
  await expect(reading).not.toHaveText(first)
  expect((await reading.innerText()).split('°')[0]).not.toEqual(first.split('°')[0])
  const second = await reading.innerText()
  await page.getByLabel('缩小地图').click()
  await map.click({ position: { x: 10, y: 130 } })
  await expect(page.getByText('请在预报范围内选机位')).toBeVisible()
  expect(await reading.innerText()).toEqual(second)
  expect(await hero.innerText()).toEqual(before)
  await page.getByRole('button', { name: '明早', exact: true }).click()
  await expect(reading).toContainText('日出')
  await page.getByLabel('清除选点').click()
  await expect(reading).toHaveCount(0)
})

test('点击带指数的地名可读到当地预报，切换模式保留机位', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  // 记录画布实际绘制的地名位置，避免依赖固定缩放级别和字体宽度。
  await page.addInitScript(() => {
    const draw = CanvasRenderingContext2D.prototype.fillText
    CanvasRenderingContext2D.prototype.fillText = function (text, x, y, ...rest) {
      if (text.startsWith('无锡 '))
        this.canvas.dataset.wuxi = JSON.stringify({ x, y, value: text.split(' ')[1] })
      draw.call(this, text, x, y, ...rest)
    }
  })
  await page.goto('/')
  await page.getByRole('button', { name: '明晚', exact: true }).click()
  const map = page.locator('.map-host')
  await map.scrollIntoViewIfNeeded()
  const ruler = page.locator('canvas[data-wuxi]')
  await expect(ruler).toBeVisible()
  const { x, y, value } = JSON.parse((await ruler.getAttribute('data-wuxi'))!)
  await map.click({ position: { x, y } })
  const reading = page.locator('.atlas output')
  await expect(reading).toContainText('无锡')
  await expect(reading).toContainText('火烧云指数 ' + value)
  await page.getByRole('button', { name: 'ECMWF', exact: true }).click()
  await expect(reading).toContainText('无锡')
  await expect(reading).not.toContainText('插值估算')
})

test('补充图层限流仅自动重试一次，失败可手动恢复且保留基础图', async ({ page }) => {
  await page.route('**/api/maps/*?preview=true', async (r) => {
    const response = await r.fetch()
    await r.fulfill({ response, json: { ...(await response.json()), preview: true } })
  })
  let requests = 0
  await page.route(/\/api\/maps\/[a-f0-9-]+$/, async (r) => {
    if (++requests <= 2)
      return r.fulfill({ status: 429, headers: { 'Retry-After': '1' }, json: { detail: '稍后重试' } })
    const response = await r.fetch()
    await r.fulfill({ response, json: { ...(await response.json()), preview: false } })
  })
  await page.goto('/')
  const atlas = page.locator('.forecast-atlas')
  await atlas.locator('.viewport').evaluate((el) => el.scrollIntoView({ block: 'center' }))
  const button = atlas.getByRole('button', { name: '重试补充图层' })
  await expect(button).toBeVisible({ timeout: 10000 })
  expect(requests).toBe(2)
  await expect(atlas.locator('.timestamp')).toContainText('GFS')
  await button.click()
  await expect(atlas.getByText(/基础预报/)).toHaveCount(0)
  expect(requests).toBe(3)
})
