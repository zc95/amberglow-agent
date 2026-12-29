import { test, expect } from './fixtures'

for (const width of [320, 1280]) {
  test('提问示例本地循环且不覆盖草稿 ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 840 })
    await page.goto('/')
    const examples = page.locator('.questions button')
    await expect(examples).toHaveCount(3)
    const first = await examples.allTextContents()
    expect(first[0]).toBe('气象AOD 会影响霞光吗？')
    await expect(examples.nth(1)).toHaveAccessibleName('周边城市有火烧云吗？')
    await expect(examples.nth(1).locator('.tag')).toHaveText('周边')
    const swap = page.getByRole('button', { name: '换一批' })
    const requests: string[] = []
    page.on('request', (r) => {
      if (r.url().includes('/api/') && !r.url().includes('/api/maps/')) requests.push(r.url())
    })
    const next = async (count: number) => {
      await swap.click()
      await expect(examples).toHaveCount(count)
      expect(new Set(await examples.allTextContents()).size).toEqual(count)
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    }
    // 21 个本地示例分七批展示，整轮无重复。
    const seen = new Set(first)
    for (let i = 1; i < 7; i++) {
      await next(3)
      for (const text of await examples.allTextContents()) seen.add(text)
    }
    expect(seen.size).toBe(21)
    await next(3)
    expect(await examples.allTextContents()).toEqual(first)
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
            steps: [],
            card: null,
          }) +
          '\n\n',
      }),
    )
    for (let i = 0; i < 6; i++) await next(3)
    const sent = page.waitForRequest('**/api/chat')
    await examples.nth(1).click()
    expect((await sent).postDataJSON().question).toBe(first[1].slice(2))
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
  const question = page.locator('.questions button').nth(1)
  await page.getByRole('button', { name: '明早', exact: true }).click()
  await expect(question).toHaveAccessibleName('周边城市有火烧云吗？')
  await page.getByRole('button', { name: '选择城市' }).click()
  await page.getByRole('button', { name: '深圳', exact: true }).click()
  await page.getByRole('button', { name: '明晚', exact: true }).click()
  await expect(question).toHaveAccessibleName('周边城市有火烧云吗？')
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
