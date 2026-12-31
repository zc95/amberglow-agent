import type { Page } from '@playwright/test'
import { test, expect } from './fixtures'

// 只替换聊天网络流，保留 SSE 解码、Vue、Markdown 和会话存储的实际路径。
async function openStream(page: Page) {
  await page.goto('/')
  const input = page.getByLabel('询问拍摄助手')
  await expect(input).toBeEnabled()
  const stream = await page.evaluateHandle(() => {
    let writer: ReadableStreamDefaultController<Uint8Array>
    const original = window.fetch
    window.fetch = async (url, init) => {
      if (url !== '/api/chat') return original(url, init)
      const body = new ReadableStream<Uint8Array>({
        start(controller) {
          writer = controller
          init?.signal?.addEventListener('abort', () => controller.close(), { once: true })
        },
      })
      return new Response(body, { headers: { 'Content-Type': 'text/event-stream' } })
    }
    const encoder = new TextEncoder()
    function send(event: object) {
      writer.enqueue(encoder.encode('data: ' + JSON.stringify(event) + '\n\n'))
    }
    return {
      send,
      finish(text: string) {
        send({ answer: [text], trace: [], mode: '回放', elapsed_ms: 1600 })
        writer.close()
      },
    }
  })
  await input.fill('晚霞拍摄怎样测光？')
  await input.press('Enter')
  await expect(page.getByRole('button', { name: '停止分析' })).toBeVisible()
  return stream
}

for (const width of [390, 1280]) {
  test('长回答按固定节奏推流，上滑不抢位，最终内容完整 ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 })
    const stream = await openStream(page)
    const paragraphs = Array.from(
      { length: 80 },
      (_, i) => '**机位 ' + (i + 1) + '** 以天空亮部测光，检查高光是否溢出，保留云层的细节。',
    )
    const text = paragraphs.join('\n\n')
    const log = page.getByRole('log')
    const answer = log.locator('.answer')
    // 在首个片段送出前开始测量，记录正文 DOM 更新与第一次可绘制帧，排除模型和网络耗时。
    const stats = await stream.evaluate(async (s, text) => {
      const log = document.querySelector<HTMLElement>('.reply')!
      const chunks = text.match(/[\s\S]{1,10}/g)!
      const start = performance.now()
      let firstFrame = 0,
        updates = 0,
        longTasks = 0,
        readingTop = 0
      const tasks = new PerformanceObserver((list) => {
        longTasks += list.getEntries().filter((e) => e.startTime >= start).length
      })
      tasks.observe({ type: 'longtask' })
      const changes = new MutationObserver((records) => {
        if (!records.some((r) => r.target instanceof Element && r.target.matches('.answer'))) return
        updates++
      })
      changes.observe(log, { childList: true, subtree: true })
      function frame() {
        if (log.querySelector('.answer')?.textContent) firstFrame = performance.now() - start
        else requestAnimationFrame(frame)
      }
      requestAnimationFrame(frame)
      for (let i = 0; i < chunks.length; i++) {
        s.send({ delta: chunks[i] })
        await new Promise((resolve) => setTimeout(resolve, 6))
        if (i === Math.floor(chunks.length / 2)) {
          log.scrollTop = 120
          readingTop = log.scrollTop
        }
      }
      await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))
      tasks.disconnect()
      changes.disconnect()
      return {
        firstFrame,
        updates,
        longTasks,
        readingTop,
        scrollEnd: log.scrollTop,
        chunks: chunks.length,
      }
    }, text)
    console.log('流式回放', width, stats)
    expect(stats.firstFrame).toBeGreaterThan(0)
    expect(stats.readingTop).toBeGreaterThan(0)
    expect(stats.scrollEnd).toBe(stats.readingTop)
    await expect(answer.locator('p')).toHaveText(paragraphs.map((p) => p.replaceAll('**', '')))
    await expect(page.getByRole('button', { name: '滚到最新消息' })).toBeVisible()
    await stream.evaluate((s, text) => s.finish(text + '\n\n核对完毕。'), text)
    await expect(answer.locator('p').last()).toHaveText('核对完毕。')
    await expect(log).toHaveJSProperty('scrollTop', stats.readingTop)
    await page.getByRole('button', { name: '滚到最新消息' }).click()
    await expect(page.getByRole('button', { name: '滚到最新消息' })).toBeHidden()
    await page.reload()
    await expect(answer.locator('p')).toHaveCount(paragraphs.length + 1)
    await expect(answer.locator('p').last()).toHaveText('核对完毕。')
  })
}

test('工具调用清空待绘制的草稿，最终正文覆盖同帧增量', async ({ page }) => {
  const stream = await openStream(page)
  await stream.evaluate((s) => {
    s.send({ delta: '草稿' })
    s.send({ delta: '待绘制' })
    s.send({ step: '核对预报', ms: 10, warning: false })
    s.send({ delta: '**核对后**' })
    s.send({ delta: '的建议' })
  })
  const answer = page.locator('.reply .answer')
  await expect(answer).toHaveText('核对后的建议')
  await stream.evaluate((s) => {
    s.send({ delta: '未定稿' })
    s.finish('**完整回答**')
  })
  await expect(answer).toHaveText('完整回答')
  await page.reload()
  await expect(answer.locator('strong')).toHaveText('完整回答')
})

test.describe('手机中断流式回答', () => {
  test.use({ hasTouch: true, isMobile: true, viewport: { width: 390, height: 844 } })
  for (const action of ['停止分析', '明晚']) {
    test(action + '后不串入下一轮或历史', async ({ page }) => {
      const stream = await openStream(page)
      await stream.evaluate((s) => s.send({ delta: '上轮半截回答' }))
      await expect(page.locator('.reply .answer')).toHaveText('上轮半截回答')
      await page.getByRole('button', { name: action, exact: true }).tap()
      const input = page.getByLabel('询问拍摄助手')
      await expect(input).toHaveValue(action === '停止分析' ? '晚霞拍摄怎样测光？' : '')
      await expect(page.locator('.reply')).toHaveCount(0)
      await input.fill('换个问题')
      await input.press('Enter')
      await expect(page.getByRole('button', { name: '停止分析' })).toBeVisible()
      await stream.evaluate((s) => s.finish('新一轮正文'))
      await expect(page.locator('.reply .answer')).toHaveText('新一轮正文')
      await page.reload()
      await expect(page.locator('.reply')).not.toContainText('上轮半截回答')
      expect(
        await page.evaluate(() => localStorage.getItem('amberglow-conversations-v1')),
      ).not.toContain('上轮半截回答')
    })
  }
})

test('助手限流和流中预算不足时保留原问题，手动重试只保存完整回答', async ({ page }) => {
  const question = '明早几点日出？'
  const limits = ['你今天已提问 50 次，请在北京时间明天零点后再试。', '当前提问人数较多，请稍后重试。']
  let attempts = 0
  await page.route('**/api/chat', (route) => {
    attempts++
    if (attempts === 1) return route.fulfill({ status: 429, body: 'Too Many Requests' })
    const detail = limits[attempts - 2]
    if (detail) return route.fulfill({ status: 429, json: { detail } })
    const events =
      attempts === limits.length + 2
        ? [{ delta: '未完成的草稿' }, { error: '今日助手剩余额度不足，请在北京时间明天零点后再试。' }]
        : [{ answer: ['重试完成'], trace: [], elapsed_ms: 20, mode: '回放' }]
    return route.fulfill({
      contentType: 'text/event-stream',
      body: events.map((event) => 'data: ' + JSON.stringify(event) + '\n\n').join(''),
    })
  })
  await page.goto('/')
  const input = page.getByLabel('询问拍摄助手')
  await input.fill(question)
  for (const error of ['请求过于频繁', ...limits, '剩余额度不足']) {
    await input.press('Enter')
    await expect(page.locator('.reply [role="alert"]')).toContainText(error)
    await expect(input).toHaveValue(question)
  }
  await input.press('Enter')
  await expect(page.locator('.reply .answer')).toHaveText('重试完成')
  await page.reload()
  await expect(page.locator('.reply .answer')).toHaveText('重试完成')
  await expect(page.locator('.reply article')).toHaveCount(1)
  expect(await page.evaluate(() => localStorage.getItem('amberglow-conversations-v1'))).not.toContain(
    '未完成的草稿',
  )
  expect(attempts).toBe(limits.length + 3)
})
