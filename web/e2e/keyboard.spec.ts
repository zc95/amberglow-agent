import { test, expect } from './fixtures'
const touchTest = test.extend({ hasTouch: true })

touchTest('移动端输入框保持在卡片内，键盘遮挡时才滚动，收起后恢复布局', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await expect(page.locator('.hero')).toBeVisible()
  const input = page.getByLabel('询问拍摄助手')
  const keyboard = page.locator('.assistant.keyboard-open')
  const bar = page.locator('.assistant .ask')
  await input.scrollIntoViewIfNeeded()
  await input.focus()
  await expect(keyboard).toHaveCount(0)

  // 桌面自动化没有系统输入法，模拟 iOS 上独立变化的可视视口与布局视口。
  async function viewport(height: number, offsetTop: number) {
    await page.evaluate(
      ([height, offsetTop]) => {
        const view = window.visualViewport!
        Object.defineProperties(view, {
          height: { value: height, configurable: true },
          offsetTop: { value: offsetTop, configurable: true },
        })
        view.dispatchEvent(new Event('resize'))
        view.dispatchEvent(new Event('scroll'))
      },
      [height, offsetTop],
    )
  }
  const bottom = () => bar.evaluate((el) => el.getBoundingClientRect().bottom)
  const initial = await bottom()
  const cardOffset = () =>
    bar.evaluate(
      (el) => el.getBoundingClientRect().top - el.closest('.assistant')!.getBoundingClientRect().top,
    )
  const before = await cardOffset()
  await viewport(700, 0)
  await expect(keyboard).toHaveCount(1)
  await expect(page.locator('.back-top')).toBeHidden()
  await expect(bar).toHaveCSS('position', 'static')
  await expect(page.locator('.ai-note')).toBeVisible()
  expect(await bottom()).toBe(initial)

  await viewport(415, 0)
  await viewport(355, 18)
  await viewport(365, 18)
  await expect.poll(bottom).toBeLessThanOrEqual(383)
  expect(await cardOffset()).toBeCloseTo(before, 0)
  const after = await bottom()
  await viewport(450, 0)
  const draft = '明早拍朝霞的方向呢？'.repeat(9)
  await input.fill(draft)
  await viewport(330, 12)
  await expect.poll(bottom).toBeLessThanOrEqual(342)
  expect(await bottom()).toBeLessThan(after)
  await expect(input).toBeFocused()
  await expect(page.getByRole('button', { name: '发送问题' })).toBeEnabled()
  await viewport(844, 0)
  await expect(keyboard).toHaveCount(0)
  await expect(input).toHaveValue(draft)
  await viewport(370, 0)
  await expect(keyboard).toHaveCount(1)
  await input.blur()
  await viewport(844, 0)
  await expect(keyboard).toHaveCount(0)
  await expect(bar).toHaveCSS('position', 'static')
})
