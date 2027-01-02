import { test, expect, readForecast } from './fixtures'

test('静态入口提供站点图标，已移除的背景图返回 404', async ({ request }) => {
  const logo = await request.get('/logo.svg')
  expect(logo.status()).toBe(200)
  expect(logo.headers()['content-type']).toContain('image/svg+xml')
  for (const path of ['/sunrise.svg', '/sunset.svg']) {
    expect((await request.get(path)).status()).toBe(404)
  }
})

const touchTest = test.extend({ hasTouch: true })
for (const width of [360, 390, 768, 1280, 1440]) {
  test('预报与地图 ' + width, async ({ page }) => {
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(e.message))
    await page.setViewportSize({ width, height: 820 })
    const fit = async () =>
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    await page.goto('/')
    await expect(page.locator('.hero')).toBeVisible()
    await fit()
    await expect(page.locator('.weather')).not.toContainText('本地 AOD / PM2.5')
    const calls: string[] = []
    page.on('request', (r) => {
      if (r.url().includes('/api/') && !r.url().includes('/api/maps/')) calls.push(r.url())
    })
    await page.getByRole('button', { name: '数据更新时间' }).click()
    await expect(page.locator('.sources tbody th')).toHaveText([/GFS/, /ECMWF/, /CAMS/, /近地天气/])
    await fit()
    await page.getByRole('button', { name: '关闭' }).click()
    await expect(page.locator('dialog')).toHaveCount(0)
    expect(calls).toHaveLength(0)
    await page.getByRole('button', { name: '选择城市' }).click()
    await page.getByRole('button', { name: '上海', exact: true }).click()
    await expect(page.locator('.location')).toContainText('上海')
    await page.getByRole('button', { name: '明晚', exact: true }).click()
    await expect(page.locator('h1')).toContainText('明日晚霞')
    await expect(page.locator('.brand')).toHaveCount(0)
    await expect(page.locator('.outlook-copy time')).toBeVisible()
    await expect(page.locator('.hero .refresh')).toHaveCount(0)
    await expect(page.locator('.filters .updated')).toBeVisible()
    const controls = await page
      .locator('.filters .location, .filters .slots, .filters .switch, .filters .updated')
      .evaluateAll((nodes) => nodes.map((node) => node.getBoundingClientRect().toJSON()))
    const [location, scenes, models, updates] = controls
    expect(location.right).toBeLessThanOrEqual(scenes.left + 1)
    expect(models.right).toBeLessThanOrEqual(updates.left + 1)
    if (width <= 780) expect(scenes.bottom).toBeLessThanOrEqual(models.top + 1)
    else expect(scenes.right).toBeLessThanOrEqual(models.left + 1)
    await expect(page.locator('.badge')).toHaveText(
      /^(值得期待|可以关注|谨慎出发|不宜出发|条件不佳|预报分歧|资料不足)$/,
    )
    await expect(page.locator('.weather')).not.toContainText('火烧云条件指数')
    await page.getByRole('button', { name: '火烧云指数说明' }).click()
    await expect(page.locator('dialog h3 strong')).toHaveText(
      await page.locator('.metrics strong').first().innerText(),
    )
    await expect(page.locator('dialog')).toContainText('指数不代表火烧云的出现概率')
    await expect(page.locator('dialog')).not.toContainText('降水概率', { useInnerText: true })
    await page.getByText('了解计算方法').click()
    const details = page.locator('dialog details[open]')
    await expect(details).toContainText('降水概率')
    await expect(details).toContainText('GFS')
    await expect(details).toContainText('ECMWF')
    await fit()
    await page.getByRole('button', { name: '关闭' }).click()
    await expect(page.locator('dialog')).toHaveCount(0)
    await expect(page.locator('.hero .metrics div > span')).toHaveText([
      '火烧云指数',
      '气溶胶 AOD',
      '能见度',
    ])
    const light = page.locator('.hero .photo-light')
    const track = light.locator('.light-track')
    if (width >= 1021) await expect(track).toBeVisible()
    else await expect(track).toBeHidden()
    const toggle = light.locator('.weather-toggle')
    await expect(light.locator('.light-times')).toContainText('蓝调时刻')
    await expect(light.locator('.light-times')).toContainText('金色时刻')
    if (width >= 1021) {
      await expect(toggle).toBeHidden()
      const facts = await page.locator('.facts').boundingBox()
      const metrics = (await page.locator('.metrics').boundingBox())!
      expect(facts!.x).toBeGreaterThan(metrics.x + metrics.width)
      const copy = (await page.locator('.outlook-copy').boundingBox())!
      expect(metrics.y).toBeGreaterThanOrEqual(copy.y + copy.height - 1)
      const active = page.locator('.slots [aria-pressed=true]')
      await active.hover()
      await expect(active).toHaveCSS('color', 'rgb(159, 60, 30)')
    } else {
      await expect(toggle).toContainText('天气')
      await expect(light.locator('.surface')).toBeHidden()
      await toggle.click()
    }
    const surface = light.getByRole('region', { name: '近地天气预报' })
    await expect(surface).toBeVisible()
    await expect(light).not.toContainText(/民用|航海|天文暮光|月升/)
    await fit()
    await expect(surface.locator('span')).toHaveText(['风速', '降水概率', '雾', 'PM2.5'])
    await expect(surface.locator('small')).toHaveText([
      /^\d\d:\d\d$/,
      /^\d\d:00–\d\d:00$/,
      /^\d\d:\d\d$/,
      /^\d\d:\d\d$/,
    ])
    const row = await surface.evaluate((el) => ({
      tops: new Set(Array.from(el.children, (cell) => cell.getBoundingClientRect().top)).size,
      overflow: el.scrollWidth > el.clientWidth,
    }))
    expect(row.tops).toBe(1)
    expect(row.overflow).toBe(false)
    await expect(surface).toHaveCSS('mask-image', 'none')
    if (width === 360) {
      await surface.evaluate((el) => {
        el.style.width = '200px'
      })
      await expect(surface).not.toHaveCSS('mask-image', 'none')
      await surface.evaluate((el) => {
        el.scrollLeft = el.scrollWidth
      })
      await expect(surface).toHaveCSS('mask-image', 'none')
      expect(
        await surface.evaluate(
          (el) =>
            el.lastElementChild!.getBoundingClientRect().right <= el.getBoundingClientRect().right + 1,
        ),
      ).toBe(true)
      await surface.evaluate((el) => {
        el.scrollLeft = 0
      })
      await expect(surface).not.toHaveCSS('mask-image', 'none')
      await surface.evaluate((el) => {
        el.style.removeProperty('width')
      })
      await expect(surface).toHaveCSS('mask-image', 'none')
    }
    await expect(page.locator('.metrics strong').last()).toHaveText('—')
    await expect(surface.locator('b').nth(1)).toHaveText('—')
    await expect(page.getByRole('button', { name: '近地天气说明' })).toHaveCount(0)
    await expect(page.locator('.weather')).toContainText('逐时分层云量')
    await expect(page.locator('.weather table')).toHaveCount(1)
    await expect(page.locator('.weather')).not.toContainText('数值预报对比')
    await expect(page.locator('.weather .surface')).toHaveCount(0)
    if (width < 1021) {
      await toggle.click()
      await expect(light.locator('.surface')).toBeHidden()
    }
    await page.getByRole('button', { name: '预报模式怎么选' }).click()
    await expect(page.locator('dialog')).toContainText('GFS（美国）')
    await expect(page.locator('dialog')).toContainText('ECMWF（欧洲）')
    await page.getByRole('button', { name: '关闭' }).click()
    await expect(page.locator('dialog')).toHaveCount(0)
    await expect(page.locator('.facts')).toContainText('参考拍摄时段')
    await expect(page.getByRole('button', { name: '刷新预报' })).toBeEnabled()
    await expect(page.getByText('出发前复查')).toHaveCount(0)
    await expect(page.getByText('关注这场')).toHaveCount(0)
    await expect(page.locator('nav')).toHaveCount(0)
    await expect(page.getByText('拍摄对比')).toHaveCount(0)
    await expect(page.locator('.heat td')).toHaveCount(15)
    await expect(page.locator('.metrics')).toContainText('火烧云指数')
    const atlas = page.locator('.forecast-atlas')
    await atlas.locator('.viewport').scrollIntoViewIfNeeded()
    await expect(page.getByRole('group', { name: '拍摄场次' })).toHaveCount(1)
    await expect(page.locator('.slots span')).toContainText(['明早', '明晚'])
    await expect(page.getByText(/后天/)).toHaveCount(0)
    await expect(page.locator('dialog')).toHaveCount(0)
    await expect(atlas.locator('.atlas canvas')).toHaveCount(3)
    await expect(atlas.getByRole('button', { name: /日落方向/ })).toBeVisible()
    if (width >= 1021) {
      await expect(track).not.toHaveClass(/morning/)
      await expect(track.locator('time')).toHaveText(
        '日落 ' + (await page.locator('.facts strong').first().innerText()),
      )
    }
    await page.getByRole('button', { name: '明早' }).click()
    await expect(atlas.getByRole('button', { name: /日出方向/ })).toBeVisible()
    if (width >= 1021) {
      await expect(track).toHaveClass(/morning/)
      await expect(track.locator('time')).toHaveText(
        '日出 ' + (await page.locator('.facts strong').first().innerText()),
      )
    }
    await expect(page.getByRole('group', { name: '预报模式' })).toHaveCount(1)
    await expect(page.locator('.filters .switch')).toBeInViewport({ ratio: 1 })
    await expect(page.locator('.filters .switch button')).toHaveText(['GFS', 'ECMWF'])
    await expect(page.locator('.switch [aria-pressed=true]')).toHaveText('GFS')
    await expect(atlas.getByRole('group', { name: '气象图层' })).toHaveCount(0)
    await page.getByRole('button', { name: 'ECMWF', exact: true }).click()
    await expect(atlas.locator('.timestamp')).toContainText('ECMWF')
    await expect(atlas.locator('table')).toHaveCount(0)
    await expect(atlas.locator('.notice')).toHaveCount(0)
    await atlas.getByRole('button', { name: '放大地图' }).click()
    await atlas.getByRole('button', { name: '缩小地图' }).click()
    await atlas.getByRole('button', { name: '回到所选城市' }).click()
    const map = page.getByRole('button', { name: /点选地图/ })
    await map.click()
    const reading = atlas.locator('output')
    await expect(reading).toContainText('°E')
    const center = await reading.innerText()
    await map.press('ArrowRight')
    await expect(reading).not.toHaveText(center)
    await fit()
    await expect(page.locator('.slots')).toBeInViewport({ ratio: 1 })
    await expect(page.locator('h1')).toContainText('明日朝霞')
    await expect(page.locator('.hero')).not.toContainText('本场评估')
    await expect(page.locator('dialog')).toHaveCount(0)
    await expect(page.locator('.hero img')).toHaveCount(0)
    await expect(page.locator('.assistant textarea')).toHaveCount(1)
    await expect(page.locator('.assistant').getByRole('group', { name: '输入模式' })).toHaveCount(0)
    await page.getByLabel('询问拍摄助手').fill('低云会挡光吗？')
    await expect(page.getByRole('button', { name: '发送问题' })).toBeEnabled()
    await fit()
    expect(errors).toEqual([])
  })
}
test('模型未配置时显示服务端提示，保留输入内容', async ({ page }) => {
  await page.goto('/')
  const input = page.getByLabel('询问拍摄助手')
  await input.fill('适合拍倒影吗？')
  await input.press('Enter')
  await expect(page.locator('.reply .failure')).toHaveText('拍摄助手尚未配置模型密钥。')
  await expect(input).toHaveValue('适合拍倒影吗？')
})

// 用固定的 SSE 回放验证会话隔离、引用与历史恢复，避免依赖模型或旧后端。
async function replayChat(page: import('@playwright/test').Page) {
  await page.route('**/api/chat', (route) => {
    const result = {
      answer: ['GFS 朝霞预报，AOD 0.16。气溶胶会影响通透度【1】。'],
      citations: [
        {
          number: 1,
          title: '摄影气象 / 气溶胶',
          document_id: 4,
          chunk_id: 12,
          page_start: 3,
          page_end: 4,
          excerpt: '气溶胶会影响通透度。',
          urls: ['https://example.org/'],
        },
      ],
      trace: [
        { step: '核对两套预报', detail: 'GFS', ms: 1 },
        {
          step: '检索摄影知识库',
          detail: '选取 2 段资料',
          ms: 2,
          retrieval: {
            vector: 20,
            keyword: 18,
            fused: 26,
            reranked: 12,
            release: 2,
            selected: 3,
            provided: 2,
          },
        },
      ],
      elapsed_ms: 4,
      tokens: null,
      mode: '回放',
    }
    return route.fulfill({
      contentType: 'text/event-stream',
      body: 'data: ' + JSON.stringify(result) + '\n\n',
    })
  })
}

test('拍摄助手关联同场对话，切换场次清空上下文', async ({ page }) => {
  await replayChat(page)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await page.getByRole('button', { name: '明早', exact: true }).click()
  const input = page.getByLabel('询问拍摄助手')
  async function ask(text: string) {
    await input.fill(text)
    const post = page.waitForRequest((r) => r.url().endsWith('/api/chat'))
    await input.press('Enter')
    const body = (await post).postDataJSON()
    await expect(input).toBeEnabled()
    return body
  }
  await input.fill('云'.repeat(121))
  await expect(input).toHaveValue('云'.repeat(100))
  await expect(page.locator('.ask .count')).toHaveText('100/100')
  const first = await ask('明日朝霞你这个暂时无法判断是啥意思')
  expect(first).not.toHaveProperty('history')
  await expect(page.locator('.reply')).toContainText('GFS')
  const second = await ask('那要不要早起？')
  expect(second).not.toHaveProperty('history')
  expect(second.snapshot_id).toBe(first.snapshot_id)
  await expect(page.locator('.reply article')).toHaveCount(2)
  await page.getByRole('button', { name: '明晚', exact: true }).click()
  await expect(page.locator('.reply')).toHaveCount(0)
  const third = await ask('朝霞质量如何')
  expect(third).not.toHaveProperty('history')
  await expect(page.locator('.reply .answer')).toContainText('朝霞')
  await expect(page.locator('h1')).toContainText('明日晚霞')
  await page.getByRole('button', { name: '清空对话' }).click()
  const clear = page.getByRole('alertdialog', { name: '清空本场对话？' })
  await clear.getByRole('button', { name: '取消', exact: true }).click()
  await expect(clear).toHaveCount(0)
  await expect(page.locator('.reply .answer')).toContainText('朝霞')
  await page.getByRole('button', { name: '清空对话' }).click()
  await clear.getByRole('button', { name: '确认清空' }).click()
  await expect(page.locator('.reply')).toHaveCount(0)
})

touchTest('移动端评估加载居中，取消后保留原场次', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await expect(page.locator('.hero')).toBeVisible()
  const original = await page.locator('h1').innerText()
  let release!: () => void
  const interrupted = new Promise<void>((resolve) => {
    release = resolve
  })
  await page.route('**/api/forecast/**', async (route) => {
    await interrupted
    await route.abort()
  })
  await page.getByLabel('刷新预报').click()
  await expect(page.getByRole('progressbar')).toBeVisible()
  const loading = page.getByRole('dialog')
  await expect(loading.locator('.step')).toHaveCount(6)
  await loading.evaluate((el) => Promise.all(el.getAnimations().map((a) => a.finished)))
  const box = (await loading.boundingBox())!
  expect(box.y + box.height / 2).toBeCloseTo(422, 0)
  expect(box.width).toBeLessThan(390)
  expect(
    await loading.locator('.modal-head').evaluate((el) => getComputedStyle(el).touchAction),
  ).not.toBe('none')
  await page.getByText('取消评估').click()
  release()
  await expect(page.locator('dialog')).toHaveCount(0)
  await expect(page.locator('h1')).toHaveText(original)
})

test('流式回答展示知识引用与检索步骤', async ({ page }) => {
  await replayChat(page)
  await page.goto('/')
  await page.getByLabel('询问拍摄助手').fill('AOD 是什么？')
  await page.getByRole('button', { name: '发送问题' }).click()
  await expect(page.locator('.reply')).toContainText('0.16')
  for (const reload of [false, true]) {
    if (reload) await page.reload()
    await page.getByRole('button', { name: '查看引用 1' }).click()
    const source = page.getByRole('region', { name: '引用资料' })
    await expect(source.locator('details[open]')).toContainText('PDF 第 3–4 页')
    await expect(source.locator('p')).toHaveText('气溶胶会影响通透度。')
    await expect(source.locator('a')).toHaveAttribute('href', 'https://example.org/')
    const trace = page.locator('.reply details.activity')
    await trace.locator('summary').click()
    for (const text of [
      '检索摄影知识库',
      'BM25 关键词召回 18 段',
      'RRF 融合去重后 26 段',
      '重排前 12 段',
      '知识库 v2',
      '最终提供 2 段',
      '引用 1 段资料',
    ])
      await expect(trace).toContainText(text)
  }
})

test('仅在提交后调用助手，输入时不发起独立搜索', async ({ page }) => {
  const calls: string[] = []
  await page.route(/\/api\/(knowledge|chat)$/, (route) => {
    calls.push(route.request().url())
    return route.abort()
  })
  await page.goto('/')
  const input = page.getByLabel('询问拍摄助手')
  await input.fill('气溶胶')
  await input.blur()
  await expect(page.getByRole('button', { name: '发送问题' })).toBeEnabled()
  expect(calls).toEqual([])
  await input.press('Enter')
  await expect(page.locator('.reply')).toBeVisible()
  await expect(input).toBeEnabled()
  expect(calls).toHaveLength(1)
  expect(calls[0]).toMatch(/\/api\/chat$/)
})

test('同场对话与执行记录刷新恢复，更新预报后隔离上下文', async ({ page }) => {
  await replayChat(page)
  await page.setViewportSize({ width: 360, height: 820 })
  await page.goto('/')
  await page.getByRole('button', { name: '明晚', exact: true }).click()
  const input = page.getByLabel('询问拍摄助手')
  for (const q of ['光板天吗', '几点拍？', '低云多吗', 'AOD 会影响霞光吗？']) {
    await input.fill(q)
    await input.press('Enter')
    await expect(input).toBeEnabled()
  }
  await page.reload()
  await expect(page.locator('h1')).toContainText('明日晚霞')
  await expect(page.locator('.reply article')).toHaveCount(4)
  await page.locator('.reply summary').first().click()
  await expect(page.locator('.reply details[open]')).toContainText('核对两套预报')
  await expect(page.locator('.reply details[open]')).not.toContainText('RAG')
  await page.getByRole('button', { name: '明早', exact: true }).click()
  await expect(page.getByRole('button', { name: '历史记录' })).toHaveCount(0)
  await expect(page.locator('.reply')).toHaveCount(0)
  await page.getByRole('button', { name: '明晚', exact: true }).click()
  await expect(page.locator('.reply details[open]')).toHaveCount(0)
  await expect(page.locator('.reply article')).toHaveCount(4)
  await page.evaluate(() => {
    const key = 'amberglow-conversations-v1'
    const list = JSON.parse(localStorage.getItem(key)!)
    for (const turn of list[0].turns) turn.snapshot = 'other'
    localStorage.setItem(key, JSON.stringify(list))
  })
  await page.reload()
  await expect(page.locator('.reply')).toContainText('旧预报')
  const post = page.waitForRequest((r) => r.url().endsWith('/api/chat'))
  await input.fill('那要早起吗？')
  await input.press('Enter')
  expect((await post).postDataJSON()).not.toHaveProperty('history')
  await expect(input).toBeEnabled()
  await page.getByRole('button', { name: '清空对话' }).click()
  await page.getByRole('button', { name: '确认清空' }).click()
  await expect(page.locator('dialog')).toHaveCount(0)
  await expect
    .poll(() => page.evaluate(() => localStorage.getItem('amberglow-conversations-v1')))
    .toBeNull()
  await page.reload()
  await expect(page.locator('.questions button')).toHaveCount(3)
})

for (const width of [360, 1280]) {
  test('拍摄助手按轮折叠，答复在折叠区外 ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 820 })
    await page.goto('/')
    await expect(page.getByRole('button', { name: '历史记录' })).toHaveCount(0)
    const input = page.getByLabel('询问拍摄助手')
    let release!: () => void
    const wait = new Promise<void>((resolve) => {
      release = resolve
    })
    const step = { step: '核对本场预报', detail: '预报时间 06:00', ms: 100, warning: false }
    const result = {
      trace: [step],
      elapsed_ms: 2300,
      tokens: 142,
      answer: ['可以先看日出方向的低云。'],
      mode: '测试模型',
    }
    await page.route('**/api/chat', async (route) => {
      await wait
      await route.fulfill({
        contentType: 'text/event-stream',
        body: [step, result].map((row) => 'data: ' + JSON.stringify(row) + '\n\n').join(''),
      })
    })
    await input.fill('明天能拍吗？')
    await input.press('Shift+Enter')
    await input.pressSequentially('AOD?')
    await expect(input).toHaveValue('明天能拍吗？\nAOD?')
    await input.press('Enter')
    const summary = page.locator('.reply summary').last()
    const details = page.locator('.reply details').last()
    await expect(summary).toHaveText('思考中')
    await expect(page.locator('.examples')).toHaveCount(0)
    await expect(details).toHaveJSProperty('open', false)
    expect((await summary.boundingBox())!.height).toBeLessThanOrEqual(32)
    await summary.click()
    await expect(details.locator('ol')).toBeVisible()
    await summary.click()
    release()
    await expect(summary).toHaveText('已处理 2 秒')
    await expect(details).toHaveJSProperty('open', false)
    await expect(page.locator('.answer')).toBeVisible()
    await expect(page.locator('.prompt')).toHaveText('明天能拍吗？ AOD?')
    await summary.press('Enter')
    await expect(details.locator('ol')).toContainText('核对本场预报')
    await expect(details.locator('.meta')).toContainText('142 tokens')
    await expect(details.getByRole('button')).toHaveCount(0)
    await input.fill('那晚一点呢？')
    await input.press('Enter')
    await expect(page.locator('.reply .answer')).toHaveCount(2)
    await expect(page.locator('.reply details').first()).toHaveJSProperty('open', true)
    await expect(details).toHaveJSProperty('open', false)
    expect(await page.locator('.reply').evaluate((el) => el.scrollWidth <= el.clientWidth)).toBeTruthy()
  })
}

test('停止分析保留草稿，不写入未完成的对话', async ({ page }) => {
  await page.goto('/')
  let release!: () => void
  const wait = new Promise<void>((resolve) => {
    release = resolve
  })
  await page.route('**/api/chat', async (route) => {
    await wait
    await route.abort()
  })
  const input = page.getByLabel('询问拍摄助手')
  await input.fill('朝霞有机会吗')
  await input.press('Enter')
  await page.getByRole('button', { name: '停止分析' }).click()
  release()
  await expect(input).toHaveValue('朝霞有机会吗')
  await expect(page.locator('.reply')).toHaveCount(0)
  await expect
    .poll(() => page.evaluate(() => localStorage.getItem('amberglow-conversations-v1')))
    .toBeNull()
})

touchTest('手机滚到助手后场次和模式仍可用，可回到顶部', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  await page.goto('/')
  const input = page.getByLabel('询问拍摄助手')
  const mode = page.getByRole('group', { name: '预报模式' })
  await expect(mode).toBeVisible()
  await expect(page.getByRole('button', { name: '问助手' })).toHaveCount(0)
  const top = page.getByRole('button', { name: '回到顶部' })
  await expect(top).toBeHidden()
  await expect(input).not.toBeInViewport()
  await input.scrollIntoViewIfNeeded()
  await expect(input).toBeInViewport({ ratio: 1 })
  await expect(page.getByRole('button', { name: '选择城市' })).toBeInViewport({ ratio: 1 })
  await expect(mode).toBeInViewport({ ratio: 1 })
  await expect(page.locator('.slots')).toBeInViewport({ ratio: 1 })
  const before = await page.evaluate(() => scrollY)
  await mode.getByRole('button', { name: 'ECMWF' }).tap()
  await expect(mode.getByRole('button', { name: 'ECMWF' })).toHaveAttribute('aria-pressed', 'true')
  expect(await page.evaluate(() => scrollY)).toBe(before)
  await expect(input).not.toBeFocused()
  await expect(top).toBeInViewport({ ratio: 1 })
  const arrow = (await top.boundingBox())!
  expect(arrow.y + arrow.height).toBeLessThan(844)
  expect(arrow.x).toBeGreaterThan(195)
  await top.click()
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0)
  await expect(top).toBeHidden()
  await expect(mode).toBeInViewport({ ratio: 1 })
})

test('快速缓存不弹进度窗，场次到期自动隐藏并跳过过期选择', async ({ page, request }) => {
  const summary = await readForecast(request)
  const event = summary.snapshot.events[1]
  await page.setViewportSize({ width: 360, height: 820 })
  const morning = summary.snapshot.events[0]
  await page.clock.install({ time: new Date(Date.parse(morning.end) - 60000) })
  await page.addInitScript(() => {
    const show = HTMLDialogElement.prototype.showModal
    HTMLDialogElement.prototype.showModal = function () {
      document.body.dataset.opened = 'yes'
      show.call(this)
    }
  })
  await page.route('**/api/forecast/**', (route) =>
    route.fulfill({
      contentType: 'text/event-stream',
      body: 'data: {"stage":1}\n\ndata: ' + JSON.stringify({ ...summary, status: 'cache' }) + '\n\n',
    }),
  )
  await page.goto('/')
  await expect(page.locator('.hero')).toBeVisible()
  await expect(page.locator('body')).not.toHaveAttribute('data-opened', 'yes')
  const slots = page.locator('.slots span')
  await expect(slots).toHaveText(['今早', '今晚', '明早', '明晚'])
  await page.clock.fastForward(61000)
  await expect(slots).toHaveText(['今晚', '明早', '明晚'])
  await expect(page.locator('h1')).toContainText('今日晚霞')
  await expect(page.locator('.facts em')).toHaveText(event.direction)
  await page.clock.fastForward(Date.parse(event.end) - Date.parse(morning.end))
  await expect(slots).toHaveText(['明早', '明晚'])
  await expect(page.locator('h1')).toContainText('明日朝霞')
  await expect(page.locator('.assistant')).not.toContainText('预报回看')
  await expect(page.locator('.facts em')).toHaveText(summary.snapshot.events[2].direction)
  await page.evaluate(
    (key) => sessionStorage.setItem('amberglow-active', key),
    event.city + event.day + event.period,
  )
  await page.reload()
  await expect(slots).toHaveText(['明早', '明晚'])
  await expect(page.locator('h1')).toContainText('明日朝霞')
  await expect(page.getByText('查看下一场')).toHaveCount(0)
  await page.getByRole('button', { name: '明晚' }).click()
  await expect(page.locator('h1')).toContainText('明日晚霞')
})

test('目录失败可重试，保留上次区县，输入拼音不再请求目录', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('amberglow-city', '320506'))
  let requests = 0
  await page.route('**/api/areas', (route) => (++requests === 1 ? route.abort() : route.continue()))
  await page.goto('/')
  await expect(page.getByRole('alert')).toContainText('城市目录加载失败')
  await page.getByRole('button', { name: '重新加载' }).click()
  const location = page.getByRole('button', { name: '选择城市' })
  await expect(location).toContainText('吴中区')
  await location.click()
  await page.locator('dialog input').fill('szwz')
  await expect(page.locator('dialog')).toContainText('吴中区')
  expect(requests).toBe(2)
})

test('跨场次更新和遗忘常用设备后不再发送旧原话与摘要', async ({ page }) => {
  const requests: Record<string, unknown>[] = []
  await page.route('**/api/chat', (route) => {
    requests.push(route.request().postDataJSON())
    const result = { answer: ['已处理'], trace: [], elapsed_ms: 5, mode: '回放' }
    return route.fulfill({
      contentType: 'text/event-stream',
      body: 'data: ' + JSON.stringify(result) + '\n\n',
    })
  })
  await page.goto('/')
  async function ask(scene: string, question: string) {
    await page.getByRole('button', { name: scene, exact: true }).click()
    const input = page.getByLabel('询问拍摄助手')
    await input.fill(question)
    await input.press('Enter')
    await expect(input).toBeEnabled()
    await expect(input).toHaveValue('')
    return requests.at(-1)
  }
  await ask('明早', '新手，平时用索尼')
  await ask('明晚', '以后改用佳能')
  await page.reload()
  await ask('明早', '忘掉我的设备')
  await page.reload()
  await ask('明晚', '我平时用什么设备？')
  expect(requests).toHaveLength(4)
  for (const req of requests) {
    expect(Object.keys(req).sort()).toEqual([
      'day',
      'forecast_model',
      'period',
      'question',
      'snapshot_id',
    ])
  }
})

for (const source of ['air', 'cloud']) {
  test('预报更新时间区分沿用旧值和缺测 ' + source, async ({ page, request }) => {
    const event = await readForecast(request)
    event.snapshot.stale_sources = [source]
    event.snapshot.stale_until = new Date(Date.now() + 7200000).toISOString()
    if (source === 'cloud') event.status = 'stale'
    event.snapshot.surface_at = null
    await page.route('**/api/forecast/*', (r) =>
      r.fulfill({ contentType: 'text/event-stream', body: 'data: ' + JSON.stringify(event) + '\n\n' }),
    )
    await page.goto('/')
    await expect(
      page.getByText(source === 'cloud' ? /云量和风速更新失败/ : /空气质量更新失败/),
    ).toBeVisible()
    await page.getByRole('button', { name: '数据更新时间' }).click()
    for (const model of source === 'cloud' ? ['GFS', 'ECMWF'] : ['CAMS']) {
      await expect(page.locator('.sources tr').filter({ hasText: model })).toContainText('沿用旧值')
    }
    await expect(page.locator('.sources tr').filter({ hasText: '近地天气' })).toContainText('缺测')
  })
}

test('北京时间跨日刷新失败时按实际日期标记场次，暂停提问直到刷新成功', async ({ page, request }) => {
  const summary = await readForecast(request)
  const snapshot = summary.snapshot
  const midnight = Date.parse(snapshot.events[2].day + 'T00:00:00+08:00')
  await page.clock.install({ time: new Date(midnight - 60000) })
  let calls = 0
  await page.route('**/api/forecast/**', (route) => {
    calls++
    if (calls === 2) return route.abort()
    const current =
      calls === 1 ? snapshot : { ...snapshot, id: crypto.randomUUID(), events: snapshot.events.slice(2) }
    return route.fulfill({
      contentType: 'text/event-stream',
      body: 'data: ' + JSON.stringify({ ...summary, snapshot: current }) + '\n\n',
    })
  })
  await page.goto('/')
  const input = page.getByRole('textbox', { name: '询问拍摄助手' })
  await expect(page.locator('h1')).toContainText('明日朝霞')
  await expect(input).toBeEnabled()
  await input.fill('明早怎么拍？')
  await page.clock.fastForward(61000)
  await expect(page.getByRole('button', { name: '重新加载' })).toBeVisible()
  await expect(page.locator('h1')).toContainText('今日朝霞', { timeout: 2000 })
  await expect(page.locator('.slots span')).toHaveText(['今早', '今晚'])
  await expect(input).toBeDisabled()
  await expect(page.locator('.ask button')).toBeDisabled()
  await page.getByRole('button', { name: '今晚', exact: true }).click()
  await expect(page.locator('h1')).toContainText('今日晚霞')
  await expect(input).toBeDisabled()
  await expect(page.locator('.assistant')).toContainText('预报已跨日，请刷新后再提问')
  await page.getByRole('button', { name: '重新加载' }).click()
  await expect(input).toBeEnabled()
  await expect(page.locator('h1')).toContainText('今日晚霞')
})

test('回退到期自动刷新，断网时阻止旧页面提问，恢复后可重试', async ({ page, request }) => {
  const summary = await readForecast(request)
  const s = summary.snapshot
  const noon = s.events[0].day + 'T12:00:00+08:00'
  const deadline = Date.parse(noon) + 7200000
  await page.clock.install({ time: new Date(deadline - 60000) })
  let calls = 0
  let questions = 0
  await page.route('**/api/chat', (r) => {
    questions++
    return r.abort()
  })
  await page.route('**/api/forecast/**', (r) => {
    calls++
    if (calls === 2) return r.abort()
    const data =
      calls === 1
        ? {
            ...summary,
            status: 'stale',
            snapshot: {
              ...s,
              cloud_at: noon,
              stale_sources: ['cloud'],
              stale_until: new Date(deadline).toISOString(),
            },
          }
        : { ...summary, snapshot: { ...s, cloud_at: noon, stale_sources: [], stale_until: null } }
    return r.fulfill({
      contentType: 'text/event-stream',
      body: 'data: ' + JSON.stringify(data) + '\n\n',
    })
  })
  await page.goto('/')
  const input = page.getByLabel('询问拍摄助手')
  await input.fill('今天还能去吗？')
  await page.clock.fastForward(61000)
  await expect(input).toBeDisabled({ timeout: 3000 })
  await expect(page.locator('.assistant')).toContainText('预报已过期')
  await expect(page.locator('.hero')).toBeHidden()
  await expect(page.locator('.slots')).toBeHidden()
  await page.locator('form.ask').dispatchEvent('submit')
  await page.getByRole('button', { name: '重新加载' }).click()
  await expect(input).toBeEnabled()
  await expect(page.locator('.hero')).toBeVisible()
  expect(questions).toBe(0)
  expect(calls).toBe(3)
  await page.clock.fastForward(60000)
  expect(calls).toBe(3)
})

test('云量到期后保留近地雷暴、降水概率和取数时间，停用指数与问答', async ({ page, request }) => {
  const summary = await readForecast(request)
  const s = summary.snapshot
  const day = s.events[0].day
  const ground = day + 'T13:59:00+08:00'
  const deadline = day + 'T14:00:00+08:00'
  await page.clock.install({ time: new Date(ground) })
  const event = s.events[1]
  event.surface = { precipitation_type: '雷暴', precipitation_probability: 95 }
  event.outlooks.GFS.shooting = { label: '不宜出发', summary: '预报有雷暴。' }
  s.surface_at = ground
  let calls = 0
  await page.route('**/api/forecast/**', (route) => {
    if (++calls === 1) {
      summary.status = 'stale'
      Object.assign(s, {
        cloud_at: day + 'T12:00:00+08:00',
        stale_sources: ['cloud'],
        stale_until: deadline,
      })
    } else {
      summary.status = 'unavailable'
      Object.assign(s, { id: '', cloud_at: null, frames: [], stale_sources: [], stale_until: null })
      event.outlooks.GFS.vividness_index = null
    }
    return route.fulfill({
      contentType: 'text/event-stream',
      body: 'data: ' + JSON.stringify(summary) + '\n\n',
    })
  })
  await page.goto('/')
  await expect(page.locator('.hero .badge')).toHaveText('不宜出发')
  await page.clock.fastForward(61000)
  await expect(page.getByText(/近地天气获取于 13:59/)).toBeVisible()
  await expect(page.locator('.hero .badge')).toHaveText('不宜出发')
  await expect(page.locator('.surface')).toContainText(/95%\s*雷暴/)
  await expect(page.locator('.metrics strong').first()).toHaveText('—')
  await expect(page.getByLabel('询问拍摄助手')).toBeDisabled()
  expect(calls).toBe(2)
})

for (const recovers of [true, false]) {
  test(
    '收到已过期的回退只补查一次，' + (recovers ? '恢复预报' : '保留手动重试'),
    async ({ page, request }) => {
      const summary = await readForecast(request)
      const deadline = Date.parse(summary.snapshot.events[0].day + 'T14:00:00+08:00')
      await page.clock.install({ time: new Date(deadline + 2000) })
      let calls = 0
      await page.route('**/api/forecast/**', (route) => {
        calls++
        const expired = calls === 1 || (!recovers && calls === 2)
        const data = expired
          ? {
              ...summary,
              status: 'stale',
              snapshot: {
                ...summary.snapshot,
                stale_sources: ['cloud'],
                stale_until: new Date(deadline).toISOString(),
              },
            }
          : summary
        return route.fulfill({
          contentType: 'text/event-stream',
          body: 'data: ' + JSON.stringify(data) + '\n\n',
        })
      })
      await page.goto('/')
      if (recovers) {
        await expect(page.locator('.hero')).toBeVisible()
        await expect(page.getByLabel('询问拍摄助手')).toBeEnabled()
      } else {
        await expect(page.getByRole('alert')).toContainText('预报已过期')
        await expect(page.locator('.hero')).toBeHidden()
      }
      await page.clock.fastForward(120000)
      expect(calls).toBe(2)
      if (!recovers) {
        await page.getByRole('button', { name: '重新加载' }).click()
        await expect(page.locator('.hero')).toBeVisible()
        expect(calls).toBe(3)
      }
    },
  )
}

test('部分字段更新时区分新取数时间和最早沿用时间', async ({ page, request }) => {
  const summary = await readForecast(request)
  const s = summary.snapshot
  const day = s.events[0].day
  await page.clock.install({ time: new Date(day + 'T13:31:00+08:00') })
  Object.assign(s, {
    surface_at: day + 'T13:30:00+08:00',
    stale_sources: ['surface'],
    stale_at: { surface: day + 'T12:00:00+08:00' },
    stale_until: day + 'T14:00:00+08:00',
  })
  await page.route('**/api/forecast/**', (r) =>
    r.fulfill({ contentType: 'text/event-stream', body: 'data: ' + JSON.stringify(summary) + '\n\n' }),
  )
  await page.goto('/')
  await page.getByRole('button', { name: '数据更新时间' }).click()
  const row = page.locator('.sources tr').filter({ hasText: '近地天气' })
  await expect(row).toContainText('13:30')
  await expect(row).toContainText('部分沿用，最早 12:00')
})

test('云量缺测时不使用快照更新时间代替来源时间', async ({ page, request }) => {
  const summary = await readForecast(request)
  const day = summary.snapshot.events[0].day
  await page.clock.install({ time: new Date(day + 'T12:30:00+08:00') })
  Object.assign(summary.snapshot, { cloud_at: null, fetched_at: day + 'T12:27:00+08:00' })
  await page.route('**/api/forecast/**', (r) =>
    r.fulfill({ contentType: 'text/event-stream', body: 'data: ' + JSON.stringify(summary) + '\n\n' }),
  )
  await page.goto('/')
  await page.getByRole('button', { name: '数据更新时间' }).click()
  await expect(page.locator('.latest')).toContainText('12:27')
  for (const model of ['GFS', 'ECMWF']) {
    const row = page.locator('.sources tr').filter({ hasText: model })
    await expect(row.locator('td').last()).toHaveText('缺测')
  }
})
