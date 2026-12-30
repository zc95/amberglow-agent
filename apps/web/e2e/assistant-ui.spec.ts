import type { Page } from '@playwright/test'
import { test, expect } from './fixtures'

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
      readings: [
        { key: '杭州', source: '查询超时', glow_index: null },
        { key: '上海', source: '地点预报', glow_index: 0 },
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
  await expect(page.locator('.reply')).toContainText('请查看下方结果。')
})

function action(city = '杭州') {
  const day = new Date(Date.now() + 32 * 3600000).toISOString().slice(0, 10)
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

test('已在目标预报时不再确认，只改模式时仍可切换', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name: '明早', exact: true }).click()
  const same = action('苏州')
  same.target.forecast_model = 'GFS'
  await ask(page, '切到苏州明早的 GFS', { action: same })
  const confirm = page.getByRole('button', { name: '确认切换' })
  await expect(confirm).toHaveCount(0)
  await ask(page, '只改成 ECMWF', { action: action('苏州') })
  await confirm.click()
  await expect(page.getByRole('button', { name: 'ECMWF', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
})

test('非法操作隐藏，过期和跨城失败保持原选择，同城切换复用快照', async ({ page }) => {
  await page.goto('/')
  const accept = page.getByRole('button', { name: '确认切换' })
  const bad = action()
  await ask(page, '未知操作', { action: { ...bad, name: 'javascript' } })
  await expect(accept).toHaveCount(0)
  await ask(page, '过期操作', {
    action: { ...bad, target: { ...bad.target, end: '2000-01-01T00:00:00+08:00' } },
  })
  await accept.click()
  await expect(page.getByRole('region', { name: '预报切换确认' })).toContainText('未切换')
  await page.route('**/api/forecast/330100?*', (r) => r.fulfill({ status: 503 }))
  await ask(page, '切到杭州', { action: action() })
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
  await ask(page, '只切换明早和模式', { action: action('苏州') })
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
  await page.route('**/api/forecast/330100?*', async (r) => {
    await hold
    await r.continue()
  })
  await ask(page, '切到杭州', { action: action() })
  const loading = page.waitForRequest('**/api/forecast/330100?*')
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
