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

for (const failure of ['偏好写入失败', '对话超出配额']) {
  test(failure + '时提示风险，重试保存不再请求模型', async ({ page }) => {
    const requests: Record<string, unknown>[] = []
    const replies = [
      reply('已记录', {
        profile_patch: { equipment: '索尼', experience: '新手' },
        memory: { equipment: '索尼', summary: '索尼拍花' },
      }),
      reply('已忘记设备', { profile_patch: { equipment: null }, reset_history: true, memory: {} }),
      reply('没有设备记录'),
    ]
    await page.route('**/api/chat', (route) => {
      requests.push(route.request().postDataJSON())
      return route.fulfill(replies.shift()!)
    })
    await page.goto('/')
    await send(page, '平时用索尼，我是新手')
    await expect(page.locator('.reply')).toContainText('已记录')
    await page.evaluate(
      ({ blocked, conversations }) => {
        const save = Storage.prototype.setItem
        Storage.prototype.setItem = function (key, value) {
          if (key === blocked && (key !== conversations || JSON.parse(value)[0].turns.length > 1))
            throw new DOMException('空间不足', 'QuotaExceededError')
          save.call(this, key, value)
        }
        Object.assign(window, {
          restoreStorage: () => {
            Storage.prototype.setItem = save
          },
        })
      },
      { blocked: failure === '偏好写入失败' ? profile : conversations, conversations },
    )
    await send(page, '忘掉设备')
    await expect(page.locator('.assistant [role=alert]')).toContainText('未完全保存')
    await expect(page.locator('.reply')).not.toContainText('已忘记设备')
    if (failure === '对话超出配额') {
      const old = await page.evaluate(
        (key) => JSON.parse(localStorage.getItem(key)!)[0].turns[0].result,
        conversations,
      )
      expect(old.reset_history).toBe(true)
      expect(old.memory).toEqual({})
    }
    await page.evaluate(() => (window as Window & { restoreStorage: () => void }).restoreStorage())
    await page.getByRole('button', { name: '重试保存' }).click()
    await expect(page.locator('.assistant [role=alert]')).toHaveCount(0)
    await expect(page.locator('.reply')).toContainText('已忘记设备')
    expect(requests).toHaveLength(2)
    await page.reload()
    await send(page, '我用什么设备')
    await expect(page.locator('.reply')).toContainText('没有设备记录')
    expect(requests[2]).toMatchObject({ profile: { experience: '新手' }, history: [] })
    expect(requests[2]).not.toHaveProperty('memory')
  })
}

for (const change of ['普通聊天', '长期偏好', '本场遗忘']) {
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
    expect(body.history).toHaveLength(1)
    expect(body.history[0]).not.toHaveProperty('topic')
    expect(body.history[0]).not.toHaveProperty('clarification')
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
        if (change === '长期偏好') localStorage.setItem(profile, JSON.stringify({ equipment: '手机' }))
        else {
          const data = JSON.parse(localStorage.getItem(conversations)!)
          const turn = structuredClone(data[0].turns[0])
          turn.at += 1
          turn.question = '另一页'
          turn.result.reset_history = change === '本场遗忘'
          data[0].turns.push(turn)
          localStorage.setItem(conversations, JSON.stringify(data))
        }
      },
      { change, conversations, profile },
    )
    await expect(page.locator('body')).toHaveAttribute('data-synced', 'yes')
    resume()
    const log = page.locator('.reply')
    if (change === '普通聊天') {
      await expect(log).toContainText('第二轮回答')
      await expect(log).toContainText('另一页')
    } else {
      await expect(log).toContainText('其他页面已更新记忆')
      await expect(page.getByLabel('询问拍摄助手')).toHaveValue('用多大光圈')
      expect(await page.evaluate((key) => localStorage.getItem(key), conversations)).not.toContain(
        '第二轮回答',
      )
    }
    await other.close()
  })
}

test('写入失败后另一页已修改偏好，提示冲突并防止旧副本覆盖', async ({ page, context }) => {
  await page.goto('/')
  await expect(page.getByLabel('询问拍摄助手')).toBeEnabled()
  await page.evaluate((key) => {
    const set = Storage.prototype.setItem
    Storage.prototype.setItem = function (k, v) {
      if (k === key) throw new DOMException('空间不足', 'QuotaExceededError')
      set.call(this, k, v)
    }
  }, profile)
  await page.route(
    '**/api/chat',
    (route) => route.fulfill(reply('已记录', { profile_patch: { equipment: '相机' } })),
    { times: 1 },
  )
  await send(page, '记住我用相机')
  const retry = page.getByRole('button', { name: '重试保存' })
  await expect(retry).toBeVisible()
  const other = await context.newPage()
  await other.goto('/api/health')
  await other.evaluate(
    (key) => localStorage.setItem(key, JSON.stringify({ equipment: '手机' })),
    profile,
  )
  await expect(page.locator('.assistant [role=alert]')).toContainText('未保存的变更已失效')
  await expect(retry).toHaveCount(0)
  await page.route('**/api/chat', (route) => route.fulfill(reply('手机')))
  const next = page.waitForRequest((r) => r.url().endsWith('/api/chat'))
  await send(page, '常用设备是什么')
  expect((await next).postDataJSON().profile).toEqual({ equipment: '手机' })
  await expect(page.locator('.reply')).toContainText('手机')
  await expect(page.locator('.assistant [role=alert]')).toHaveCount(0)
  await other.close()
})
