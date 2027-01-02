import type { QuestionExample } from '../src/types/api'
import { test, expect } from './fixtures'

for (const width of [320, 1280]) {
  test('提问示例本地循环且不覆盖草稿 ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 840 })
    await page.route('**/api/privacy', (r) => r.fulfill({ json: { tracking: true, archive: true } }))
    const response = page.waitForResponse('**/api/chat/examples')
    await page.goto('/')
    const rows: QuestionExample[] = await (await response).json()
    const expected = rows.map((row) => row.label + row.question)
    const examples = page.locator('.questions button')
    await expect(examples).toHaveCount(3)
    await expect(page.getByText('为排查问题', { exact: false })).toBeVisible()
    const first = expected.slice(0, 3)
    await expect(examples).toHaveText(first)
    await expect(examples.nth(1)).toHaveAccessibleName(rows[1].question)
    await expect(examples.nth(1).locator('.tag')).toHaveText(rows[1].label)
    const swap = page.getByRole('button', { name: '换一批' })
    const requests: string[] = []
    page.on('request', (r) => {
      if (r.url().endsWith('/api/events')) return
      if (r.url().includes('/api/') && !r.url().includes('/api/maps/')) requests.push(r.url())
    })
    const next = async (offset: number) => {
      await swap.click()
      await expect(examples).toHaveText(expected.slice(offset, offset + 3))
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    }
    // 按后台顺序完整走一轮，避免将题目数量、页数和文案写死在测试里。
    for (let i = 3; i < expected.length; i += 3) await next(i)
    await next(0)
    const input = page.getByLabel('询问拍摄助手')
    await input.fill('我的草稿')
    await next(3)
    await expect(examples.first()).toBeDisabled()
    await expect(input).toHaveValue('我的草稿')
    expect(requests).toEqual([])
    await input.fill('')
    await page.route('**/api/chat', (r) =>
      r.fulfill({
        contentType: 'text/event-stream',
        body:
          'data: ' +
          JSON.stringify({
            answer: ['测试回答'],
            trace: [],
            elapsed_ms: 10,
            mode: 'test',
            tokens: null,
          }) +
          '\n\n',
      }),
    )
    await page.reload()
    await expect(examples).toHaveText(first)
    requests.length = 0
    const sent = page.waitForRequest('**/api/chat')
    const tracked = page.waitForRequest(
      (r) => r.url().endsWith('/api/events') && r.postDataJSON().events.includes('ask'),
    )
    await examples.nth(1).click()
    const chat = await sent
    expect(chat.postDataJSON().question).toBe(rows[1].question)
    // 示例和提问使用同一访客号，单独上报固定事件名，不在埋点中重复发送原文。
    const batch = (await tracked).postDataJSON()
    expect(batch.browser).toMatch(/^[0-9a-f]{32}$/)
    expect(batch.events.slice(-2)).toEqual(['example', 'ask'])
    expect(Object.keys(batch).sort()).toEqual(['browser', 'events'])
    expect(chat.headers()['x-ag-visit']).toBe(batch.browser)
    await expect(page.locator('.answer')).toContainText('测试回答')
    await expect(page.locator('.examples')).toHaveCount(0)
    expect(requests).toHaveLength(1)
    await page.reload()
    await expect(page.locator('.answer')).toContainText('测试回答')
    await expect(page.locator('.examples')).toHaveCount(0)
    await page.getByRole('button', { name: '清空对话' }).click()
    await page.getByRole('button', { name: '确认清空' }).click()
    await expect(examples).toHaveCount(3)
    expect(await examples.allTextContents()).toEqual(first)
  })
}

test('跨城市和场次复用同一份通用示例', async ({ page }) => {
  let loads = 0
  page.on('request', (r) => {
    if (r.url().endsWith('/api/chat/examples')) loads++
  })
  await page.goto('/')
  const questions = page.locator('.questions button')
  await expect(questions).toHaveCount(3)
  const first = await questions.allTextContents()
  const nextPage = async () => {
    await page.getByRole('button', { name: '换一批' }).click()
    await expect(questions).not.toHaveText(first)
  }
  await nextPage()
  // 日落后默认可能已经是明早，选择一个未选中的场次才会触发重置。
  const periods = page.getByRole('group', { name: '拍摄场次' })
  await periods.getByRole('button', { pressed: false }).first().click()
  await expect(questions).toHaveText(first)
  await nextPage()
  await page.getByRole('button', { name: '选择城市' }).click()
  await page.getByRole('button', { name: '深圳', exact: true }).click()
  await expect(questions).toHaveText(first)
  expect(loads).toBe(1)
})

test('示例加载失败不影响手动提问和预报', async ({ page }) => {
  await page.route('**/api/chat/examples', (route) => route.fulfill({ status: 503, body: '{}' }))
  const failed = page.waitForResponse(
    (r) => r.url().includes('/api/chat/examples') && r.status() === 503,
  )
  await page.goto('/')
  await failed
  await expect(page.locator('.hero')).toBeVisible()
  await expect(page.locator('.examples')).toHaveCount(0)
  const input = page.getByLabel('询问拍摄助手')
  await input.fill('几点拍？')
  await input.press('Enter')
  await expect(page.locator('.reply .failure')).toHaveText('拍摄助手尚未配置模型密钥。')
  await expect(input).toHaveValue('几点拍？')
})

for (const policy of ['disabled', 'unavailable']) {
  test('关闭统计或配置不可用时不生成访客编号 ' + policy, async ({ page }) => {
    const events: string[] = []
    page.on('request', (r) => {
      if (r.url().endsWith('/api/events') || r.headers()['x-ag-visit']) events.push(r.url())
    })
    if (policy === 'unavailable') await page.route('**/api/privacy', (r) => r.abort())
    await page.goto('/')
    await expect(page.locator('.questions button')).toHaveCount(3)
    await page.getByLabel('询问拍摄助手').fill('测试')
    await page.evaluate(() => window.dispatchEvent(new Event('pagehide')))
    expect(await page.evaluate(() => localStorage.getItem('ag-visit'))).toBeNull()
    expect(events).toEqual([])
    await expect(page.getByText('为排查问题', { exact: false })).toHaveCount(0)
  })
}
