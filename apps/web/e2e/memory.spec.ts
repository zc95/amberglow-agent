import type { Page } from '@playwright/test'
import { test, expect } from './fixtures'

const conversations = 'amberglow-conversations-v1'
const profile = 'amberglow-profile-v1'

function reply(answer: string, fields = {}) {
  const payload = { answer: [answer], trace: [], elapsed_ms: 3, mode: '回放', ...fields }
  return { contentType: 'text/event-stream', body: 'data: ' + JSON.stringify(payload) + '\n\n' }
}

async function send(page: Page, text: string) {
  const input = page.getByLabel('询问拍摄助手')
  await input.fill(text)
  await input.press('Enter')
}

test('本地记录写入失败可重试，旧偏好不回传', async ({ page }) => {
  await page.goto('/')
  await page.evaluate(
    ({ profile, conversations }) => {
      localStorage.setItem(profile, JSON.stringify({ equipment: '旧相机' }))
      const orig = Storage.prototype.setItem
      Storage.prototype.setItem = function (k, v) {
        if (k === conversations) {
          Storage.prototype.setItem = orig
          throw new DOMException('空间不足', 'QuotaExceededError')
        }
        orig.call(this, k, v)
      }
    },
    { profile, conversations },
  )
  const requests: Record<string, unknown>[] = []
  await page.route('**/api/chat', (route) => {
    requests.push(route.request().postDataJSON())
    return route.fulfill(reply('已记录'))
  })
  await send(page, '我平时用手机')
  await expect(page.locator('.assistant [role=alert]')).toContainText('未完全保存')
  await page.getByRole('button', { name: '重试保存' }).click()
  await expect(page.locator('.assistant [role=alert]')).toHaveCount(0)
  expect(requests).toHaveLength(1)
  expect(requests[0]).not.toHaveProperty('profile')
  await page.reload()
  await expect(page.locator('.reply')).toContainText('已记录')
})

test('清空失败保留历史，确认清空全部才删除旧版偏好', async ({ page }) => {
  await page.goto('/')
  await page.evaluate((key) => localStorage.setItem(key, '{}'), profile)
  await page.route('**/api/chat', (route) => route.fulfill(reply('已处理')))
  await send(page, '怎么拍花')
  await expect(page.locator('.reply')).toContainText('已处理')
  await page.route('**/api/chat/memory?*', (route) => {
    const url = new URL(route.request().url())
    for (const name of ['city', 'day', 'period']) expect(url.searchParams.get(name)).toBeTruthy()
    return route.fulfill({ status: 503 })
  })
  await page.getByRole('button', { name: '清空对话' }).click()
  await page.getByRole('button', { name: '确认清空' }).click()
  await expect(page.locator('.assistant [role=alert]')).toContainText('本地记录已保留')
  await expect(page.locator('.reply')).toContainText('已处理')
  await page.getByRole('button', { name: '清空所有聊天记忆' }).click()
  const del = page.waitForRequest((r) => r.url().endsWith('/chat/memory') && r.method() === 'DELETE')
  await page.getByRole('button', { name: '确认清空' }).click()
  await del
  await expect(page.locator('.reply')).toHaveCount(0)
  expect(await page.evaluate((key) => localStorage.getItem(key), profile)).toBeNull()
})

for (const change of ['旧版偏好', '本场清空', '另一页问答']) {
  test('另一标签页更新' + change + '时检查进行中的问答', async ({ page, context }) => {
    await page.goto('/')
    await page.route(
      '**/api/chat',
      (route) => route.fulfill(reply('第一轮', { topic: { period: 'morning' }, clarification: true })),
      { times: 1 },
    )
    await send(page, '怎么拍花')
    await expect(page.locator('.reply')).toContainText('第一轮')
    const other = await context.newPage()
    await other.goto('/api/health')
    let resume!: () => void
    const hold = new Promise<void>((resolve) => {
      resume = resolve
    })
    await page.route('**/api/chat', async (route) => {
      await hold
      await route.fulfill(reply('第二轮回答'))
    })
    const post = page.waitForRequest((r) => r.url().endsWith('/api/chat'))
    await send(page, '用多大光圈')
    const body = (await post).postDataJSON()
    expect(body).not.toHaveProperty('history')
    expect(body).not.toHaveProperty('memory')
    await page.evaluate(() =>
      window.addEventListener(
        'storage',
        () => {
          document.body.dataset.synced = 'yes'
        },
        { once: true },
      ),
    )
    await other.evaluate(
      ({ change, conversations, profile }) => {
        if (change === '旧版偏好') localStorage.setItem(profile, '[]')
        else if (change === '本场清空') localStorage.removeItem(conversations)
        else {
          const data = JSON.parse(localStorage.getItem(conversations)!)
          const turn = structuredClone(data[0].turns[0])
          turn.at += 1
          turn.question = '另一页'

          data[0].turns.push(turn)
          localStorage.setItem(conversations, JSON.stringify(data))
        }
      },
      { change, conversations, profile },
    )
    await expect(page.locator('body')).toHaveAttribute('data-synced', 'yes')
    resume()
    const log = page.locator('.reply')
    if (change === '旧版偏好') {
      await expect(log).toContainText('第二轮回答')
      expect(body).not.toHaveProperty('profile')
    } else {
      await expect(log).toContainText('其他页面已更新记忆')
      await expect(page.getByLabel('询问拍摄助手')).toHaveValue('用多大光圈')
      expect(await page.evaluate((key) => localStorage.getItem(key) ?? '', conversations)).not.toContain(
        '第二轮回答',
      )
    }
    await other.close()
  })
}

test('写入失败后另一页已清空历史，提示冲突并防止旧副本覆盖', async ({ page, context }) => {
  await page.goto('/')
  await expect(page.getByLabel('询问拍摄助手')).toBeEnabled()
  await page.evaluate((key) => {
    const set = Storage.prototype.setItem
    Storage.prototype.setItem = function (k, v) {
      if (k === key) {
        Storage.prototype.setItem = set
        throw new DOMException('空间不足', 'QuotaExceededError')
      }
      set.call(this, k, v)
    }
  }, conversations)
  await page.route('**/api/chat', (route) => route.fulfill(reply('已记录')), { times: 1 })
  await send(page, '记住我用相机')
  const retry = page.getByRole('button', { name: '重试保存' })
  await expect(retry).toBeVisible()
  const other = await context.newPage()
  await other.goto('/api/health')
  await other.evaluate((key) => localStorage.setItem(key, '[]'), conversations)
  await expect(page.locator('.assistant [role=alert]')).toContainText('未保存的变更已失效')
  await expect(retry).toHaveCount(0)
  await page.route('**/api/chat', (route) => route.fulfill(reply('手机')))
  const next = page.waitForRequest((r) => r.url().endsWith('/api/chat'))
  await send(page, '常用设备是什么')
  expect((await next).postDataJSON()).not.toHaveProperty('profile')
  await expect(page.locator('.reply')).toContainText('手机')
  await expect(page.locator('.assistant [role=alert]')).toHaveCount(0)
  await other.close()
})

for (const action of ['取消', '确认遗忘', '已过期']) {
  test('遗忘提议必须由用户决定 · ' + action, async ({ page }) => {
    const revision = '83f59d04-2f52-47b8-9ef6-20b4c3c24dbf'
    const decisions: Record<string, unknown>[] = []
    await page.route('**/api/chat', (r) =>
      r.fulfill(reply('确认后才会删除。', { forget: { revision, fields: ['profile.equipment'] } })),
    )
    await page.route('**/api/chat/memory/forget', (r) => {
      decisions.push(r.request().postDataJSON())
      return action === '已过期'
        ? r.fulfill({ status: 409, json: { detail: '确认已失效' } })
        : r.fulfill({ status: 204 })
    })
    await page.goto('/')
    await send(page, '忘记我的设备')
    const dialog = page.getByRole('alertdialog')
    await expect(dialog).toContainText('常用设备')
    expect(decisions).toHaveLength(0)
    await dialog.getByRole('button', { name: action === '取消' ? '取消' : '确认遗忘' }).click()
    await expect.poll(() => decisions.length).toBe(1)
    expect(decisions[0]).toMatchObject({ revision, confirm: action !== '取消' })
    expect(decisions[0]).not.toHaveProperty('fields')
    if (action === '已过期')
      await expect(page.locator('.assistant [role=alert]')).toContainText('确认已失效')
    expect(await page.evaluate((key) => localStorage.getItem(key), conversations)).not.toContain(
      revision,
    )
    await page.reload()
    await expect(page.locator('.reply')).toContainText('确认后才会删除')
    await expect(dialog).toHaveCount(0)
  })
}
