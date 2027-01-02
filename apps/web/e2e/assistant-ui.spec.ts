import type { Page } from '@playwright/test'
import { test, expect, readForecast } from './fixtures'

async function ask(page: Page, question: string, fields: object) {
  await page.route(
    '**/api/chat',
    (route) => {
      const payload = {
        answer: ['请查看下方结果。'],
        trace: [],
        elapsed_ms: 10,
        mode: '回放',
        ...fields,
      }
      return route.fulfill({
        contentType: 'text/event-stream',
        body: 'data: ' + JSON.stringify(payload) + '\n\n',
      })
    },
    { times: 1 },
  )
  const input = page.getByLabel('询问拍摄助手')
  await input.fill(question)
  await input.press('Enter')
  await expect(page.locator('.reply article').last()).toContainText('请查看下方结果。')
}

test('按类型呈现周边读数，历史回看兼容缺测、零值和未知组件', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  const card = {
    type: 'nearby_glow',
    version: 1,
    data: {
      day: '2026-12-30',
      period: 'evening',
      forecast_model: 'GFS',
      preview: true,
      readings: [
        { key: '330100', source: '查询超时', glow_index: null },
        { key: '310000', source: '地点预报', glow_index: 0 },
        { key: '320200', source: '地图插值估算', glow_index: 73 },
      ],
    },
  }
  await ask(page, '附近哪里拍晚霞？', {
    components: [card, { ...card, version: 2 }, { ...card, type: 'script' }, { ...card, data: {} }],
  })
  const panel = page.getByRole('region', { name: '周边火烧云指数' })
  await expect(panel).toHaveCount(1)
  const rows = panel.getByRole('listitem')
  await expect(rows).toHaveText([/无锡.*地图插值估算.*73/, /上海.*地点预报.*0/, /杭州.*查询超时.*—/])
  await page.reload()
  await expect(rows).toHaveCount(3)
  await expect(panel).toContainText('区域数据未补齐')
  await expect(page.locator('.reply')).toContainText('请查看下方结果。')
})

test('只回看有效的本场问答，引用保留证据编号并过滤不安全链接', async ({ page }) => {
  await page.goto('/')
  await ask(page, '核对资料', {
    citations: [
      {
        number: 1,
        title: '摄影 / 曝光',
        document_id: 12,
        chunk_id: 35,
        excerpt: '检查直方图',
        urls: ['https://example.org/exposure', 'javascript:alert(1)'],
      },
    ],
  })
  await page.evaluate(() => {
    const key = 'amberglow-conversations-v1'
    const data = JSON.parse(localStorage.getItem(key)!)
    const turn = data[0].turns[0]
    data[0].turns.push({ ...turn, question: '缺少模式', forecast_model: undefined })
    const invalid = structuredClone(turn)
    invalid.question = '缺少证据编号'
    invalid.result.citations[0].chunk_id = null
    data[0].turns.push(invalid)
    localStorage.setItem(key, JSON.stringify(data))
  })
  await page.reload()
  await expect(page.locator('.reply article')).toHaveCount(1)
  const sources = page.getByRole('region', { name: '引用资料' })
  await expect(sources.locator('summary')).toHaveText([/曝光/])
  await sources.locator('summary').click()
  await expect(sources.getByRole('link')).toHaveCount(1)
  await expect(sources.getByRole('link')).toHaveAttribute('href', 'https://example.org/exposure')
})

function action(city = '330100', day = new Date(Date.now() + 32 * 3600000).toISOString().slice(0, 10)) {
  return {
    name: 'switch_forecast',
    id: crypto.randomUUID(),
    target: { city, day, period: 'morning', forecast_model: 'ECMWF', end: day + 'T07:00:00+08:00' },
  }
}

test('用户确认前不查杭州，取消、刷新不重放，确认后一次切到明早 ECMWF', async ({ page }) => {
  await page.goto('/')
  let loads = 0
  page.on('request', (r) => {
    if (r.url().includes('/forecast/330100')) loads++
  })
  const question = '切到杭州明早的 ECMWF'
  await ask(page, question, { action: action() })
  const panel = page.getByRole('region', { name: '预报切换确认' })
  await expect(panel).toContainText(/杭州.*朝霞.*ECMWF/)
  await panel.getByRole('button', { name: '取消' }).click()
  await expect(panel).toContainText('已取消')
  await expect(page.getByLabel('选择城市')).toContainText('苏州')
  await ask(page, question, { action: action() })
  await expect(panel).toHaveCount(1)
  await page.reload()
  await expect(page.locator('.reply article')).toHaveCount(2)
  await expect(panel).toHaveCount(0)
  await ask(page, question, { action: action() })
  expect(loads).toBe(0)
  await panel.getByRole('button', { name: '确认切换' }).click()
  await expect(page.getByLabel('选择城市')).toContainText('杭州')
  await expect(page.getByRole('button', { name: '明早', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await expect(page.getByRole('button', { name: 'ECMWF', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  expect(loads).toBe(1)
})

test('同场对比只在另一模式指数更高时提示，确认后切换', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name: '明早', exact: true }).click()
  const same = action('320500')
  same.target.forecast_model = 'GFS'
  await ask(page, '切到苏州明早的 GFS', { action: same })
  const confirm = page.getByRole('button', { name: '确认切换' })
  await expect(confirm).toHaveCount(0)
  await ask(page, '只改成 ECMWF', { action: action('320500') })
  await expect(confirm).toHaveCount(0)
  for (const glow of [
    { GFS: 10, ECMWF: 10 },
    { GFS: 15, ECMWF: 5 },
    { GFS: null, ECMWF: 9 },
  ]) {
    await ask(page, '比较两套预报', { action: { ...action('320500'), glow } })
    await expect(confirm).toHaveCount(0)
  }
  await ask(page, '两种预报模式的低云量相差多少？', {
    action: { ...action('320500'), glow: { GFS: 0, ECMWF: 42 } },
  })
  const panel = page.getByRole('region', { name: '预报切换确认' })
  await expect(panel).toContainText('ECMWF 预报的火烧云指数更高')
  await expect(panel).toContainText('当前 GFS 0 · ECMWF 42')
  await expect(page.getByRole('button', { name: 'GFS', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await confirm.click()
  await expect(page.getByRole('button', { name: 'ECMWF', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
})

test('非法操作隐藏，过期和跨城失败保持原选择，同城切换复用快照', async ({ page, request }) => {
  // 用预报当天的中午作为起点，避免夜间运行时默认场次已经是明早。
  const { snapshot } = await readForecast(request)
  const tomorrow = snapshot.events[2].day
  await page.clock.install({ time: new Date(snapshot.events[0].day + 'T12:00:00+08:00') })
  await page.goto('/')
  await expect(page.getByRole('button', { name: '今晚', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  const accept = page.getByRole('button', { name: '确认切换' })
  const bad = action('330100', tomorrow)
  await ask(page, '未知操作', { action: { ...bad, name: 'javascript' } })
  await expect(accept).toHaveCount(0)
  await ask(page, '过期操作', {
    action: { ...bad, target: { ...bad.target, end: '2000-01-01T00:00:00+08:00' } },
  })
  await accept.click()
  await expect(page.getByRole('region', { name: '预报切换确认' })).toContainText('未切换')
  await page.route('**/api/forecast/330100', (r) => r.fulfill({ status: 503 }))
  await ask(page, '切到杭州', { action: action('330100', tomorrow) })
  await accept.click()
  await expect(page.getByRole('region', { name: '预报切换确认' })).toContainText('未切换')
  await expect(page.getByLabel('选择城市')).toContainText('苏州')
  await expect(page.getByRole('button', { name: 'GFS', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  let loads = 0
  page.on('request', (r) => {
    if (r.url().includes('/api/forecast/')) loads++
  })
  await ask(page, '只切换明早和模式', { action: action('320500', tomorrow) })
  await accept.click()
  await expect(page.getByRole('button', { name: '明早', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await expect(page.getByRole('button', { name: 'ECMWF', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  expect(loads).toBe(0)
})

test('跨城等待期间手动切换模式，迟到的响应不能覆盖用户选择', async ({ page }) => {
  await page.goto('/')
  const { promise: hold, resolve } = Promise.withResolvers<void>()
  await page.route('**/api/forecast/330100', async (r) => {
    await hold
    await r.continue()
  })
  await ask(page, '切到杭州', { action: action() })
  const loading = page.waitForRequest('**/api/forecast/330100')
  await page.getByRole('button', { name: '确认切换' }).click()
  const request = await loading
  const cancelled = page.waitForEvent('requestfailed', (r) => r === request)
  await page
    .getByRole('button', { name: 'ECMWF', exact: true })
    .evaluate((el: HTMLButtonElement) => el.click())
  resolve()
  await cancelled
  await expect(page.getByLabel('选择城市')).toContainText('苏州')
  await expect(page.getByRole('button', { name: 'ECMWF', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
})

async function comparePlaces(
  page: Page,
  readings: { key: string; source: string; glow_index: number | null }[] = [
    { key: '330400', source: '地点预报', glow_index: 0 },
    { key: '320200', source: '地图插值估算', glow_index: 73 },
    { key: '330500', source: '暂无数据', glow_index: null },
  ],
) {
  const prompt = '比较周边三个城市的火烧云指数'
  await page.route('**/api/chat', (route) => {
    const { day, period, forecast_model } = route.request().postDataJSON()
    const data = {
      day,
      period,
      forecast_model,
      readings,
    }
    return route.fulfill({
      contentType: 'text/event-stream',
      body:
        'data: ' +
        JSON.stringify({
          answer: ['周边地点对比'],
          trace: [],
          elapsed_ms: 10,
          mode: '回放',
          components: [{ type: 'nearby_glow', version: 1, data }],
        }) +
        '\n\n',
    })
  })
  await page.goto('/')
  await page.getByRole('button', { name: prompt }).click()
  const panel = page.getByRole('region', { name: '周边火烧云指数' })
  await expect(panel).toBeVisible()
  return panel
}

for (const width of [320, 390, 1280]) {
  test('地图联动定位、查看全部与清除，不切换城市或重复查询 ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 })
    const panel = await comparePlaces(page)
    const requests: string[] = []
    page.on('request', (request) => {
      if (/\/api\/(forecast\/|chat$)/.test(request.url())) requests.push(request.url())
    })
    const pin = page.locator('.comparison-pin')
    await expect(panel.getByRole('button', { name: /看地图/ })).toHaveCount(3)
    await expect(panel.getByText('看地图').first()).toBeVisible()
    expect(await panel.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
    const row = panel.getByRole('button', { name: /无锡.*看地图/ })
    if (width === 1280) await row.press('Enter')
    else await row.getByText('看地图').click()
    await expect(pin).toHaveAccessibleName('无锡 · 73 · 地图插值估算')
    await expect(panel.getByRole('button', { name: /无锡/ })).toHaveAttribute('aria-pressed', 'true')
    await expect(pin).toBeInViewport()
    await panel.getByRole('button', { name: '在地图上查看全部' }).click()
    await expect(pin).toHaveText(['无锡 73', '嘉兴 0', '湖州 —'])
    for (const label of await pin.all()) await expect(label).toBeInViewport()
    await expect(panel.getByRole('button', { name: /无锡/ })).toHaveAttribute('aria-pressed', 'false')
    const controls = page.getByRole('group', { name: '地图标注' })
    await expect(controls).toContainText('暂无数据')
    await controls.getByRole('button', { name: /嘉兴/ }).click()
    await expect(pin).toHaveText('嘉兴 0')
    await controls.getByRole('button', { name: '清除地图标注' }).click()
    await expect(pin).toHaveCount(0)
    await expect(page.getByLabel('选择城市')).toContainText('苏州')
    expect(requests).toEqual([])
    await panel.getByRole('button', { name: '在地图上查看全部' }).click()
    await page.getByRole('button', { name: 'ECMWF', exact: true }).click()
    await expect(pin).toHaveCount(0)
    await expect(panel).toContainText('仅供回看')
    await expect(panel.getByText('看地图')).toHaveCount(0)
    await expect(panel.getByRole('button')).toHaveCount(0)
  })
}

for (const width of [320, 1280]) {
  test('地图联动回看延安旧卡片，运城在南边界附近，减少空白并避开署名 ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 })
    await page.addInitScript(() => localStorage.setItem('amberglow-city', '610600'))
    const panel = await comparePlaces(page, [
      { key: '140800', source: '地点预报', glow_index: 68 },
      { key: '610627', source: '地点预报', glow_index: 91 },
    ])
    await panel.getByRole('button', { name: /运城/ }).click()
    const pin = page.locator('.comparison-pin')
    await expect(pin).toHaveText('运城 68')
    await expect(pin).toBeInViewport({ ratio: 1 })
    const map = (await page.locator('.map-host').boundingBox())!
    const label = (await pin.boundingBox())!
    const credit = (await page.locator('.atlas .credit').boundingBox())!
    const tools = (await page.locator('.atlas .tools').boundingBox())!
    expect(label.y).toBeGreaterThan(map.y + map.height / 2)
    expect(label.y + label.height + 14).toBeLessThan(credit.y)
    expect(label.x + label.width).toBeLessThan(tools.x)
    await panel.getByRole('button', { name: /甘泉县/ }).click()
    await expect(pin).toHaveText('甘泉县 91')
    await expect(pin).toBeInViewport({ ratio: 1 })
    await expect(page.getByLabel('选择城市')).toContainText('延安')
  })
}

test('地图联动在底图失败时保留卡片，重试后只显示最后一次选择', async ({ page }) => {
  await page.route('**/api/maps/base/**', (route) => route.fulfill({ status: 404 }))
  const panel = await comparePlaces(page)
  await panel.getByRole('button', { name: /无锡/ }).click()
  await expect(page.getByText(/底图加载失败/)).toBeVisible()
  await panel.getByRole('button', { name: /嘉兴/ }).click()
  await expect(panel).toContainText('地图插值估算')
  await page.unroute('**/api/maps/base/**')
  await page.locator('.forecast-atlas').getByRole('button', { name: '重试' }).click()
  await expect(page.locator('.comparison-pin')).toHaveText('嘉兴 0')
  await page.getByRole('button', { name: '回到所选城市' }).click()
  await expect(page.locator('.comparison-pin')).toHaveCount(0)
})

test('地图联动在底图加载期间切换模式不会应用旧标注', async ({ page }) => {
  let unblock!: () => void
  const gate = new Promise<void>((resolve) => {
    unblock = resolve
  })
  await page.route('**/api/maps/base/**', async (route) => {
    await gate
    await route.continue()
  })
  const panel = await comparePlaces(page)
  await panel.getByRole('button', { name: /无锡/ }).click()
  await expect(page.getByRole('group', { name: '地图标注' })).toBeVisible()
  await page.getByRole('button', { name: 'ECMWF', exact: true }).click()
  await expect(panel).toContainText('仅供回看')
  unblock()
  await expect(page.getByRole('button', { name: '放大地图' })).toBeVisible()
  await expect(page.locator('.comparison-pin')).toHaveCount(0)
})

test('城市与区县同场比较时保留六条读数和回看', async ({ page }) => {
  const readings = ['320200', '330400', '330500', '320508', '320506', '320507'].map((key, i) => ({
    key,
    source: '地点预报',
    glow_index: 10 + i,
  }))
  const card = await comparePlaces(page, readings)
  await expect(card.getByRole('listitem')).toHaveCount(6, { timeout: 3000 })
  await expect(card.getByRole('listitem').first()).toContainText('相城区')
  await card.getByRole('button', { name: '在地图上查看全部' }).click()
  await expect(page.locator('.comparison-pin')).toHaveCount(6)
  await page.reload()
  await expect(card.getByRole('listitem')).toHaveCount(6)
})
