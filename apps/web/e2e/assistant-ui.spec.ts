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
