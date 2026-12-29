import { test, expect } from './fixtures'
const touchTest = test.extend({ hasTouch: true })

touchTest('手机搜索地点时，结果数量变化不移动弹窗和搜索框', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await page.getByRole('button', { name: '选择城市' }).tap()
  const dialog = page.getByRole('dialog')
  const search = dialog.getByLabel('搜索地点')
  await search.tap()
  const box = await dialog.boundingBox()
  const input = await search.boundingBox()
  for (const query of ['江', '溧阳', '溧阳不存在', '']) {
    await search.fill(query)
    if (query === '溧阳') await expect(dialog.locator('.result')).toHaveText([/溧阳市/])
    await expect(search).toBeFocused()
    expect(await dialog.boundingBox()).toEqual(box)
    expect(await search.boundingBox()).toEqual(input)
  }
})

touchTest('移动端弹窗贴底，短拖回弹，长拖关闭，正文独立滚动', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 740 })
  await page.goto('/')
  await expect(page.locator('.hero')).toBeVisible()
  const open = page.getByRole('button', { name: '选择城市' })
  await open.click()
  const dialog = page.locator('dialog')
  // 等弹窗动画真正结束后再测量位置，避免在过渡中间读取到临时坐标。
  const settle = () =>
    dialog.evaluate(async (el) => {
      await Promise.all(el.getAnimations().map((a) => a.finished))
    })
  await settle()
  const box = (await dialog.boundingBox())!
  expect(box.y + box.height).toBeCloseTo(740, 0)
  expect(box.width).toBe(390)
  const title = dialog.locator('.modal-head h2')
  await expect(title).toHaveCSS('text-align', 'center')
  await expect(title).toHaveCSS('font-size', '18px')
  await expect(title).toHaveCSS('font-weight', '600')
  await expect(title).toHaveCSS('line-height', '24px')
  const heading = (await title.boundingBox())!
  expect(heading.x + heading.width / 2).toBeCloseTo(box.x + box.width / 2, 0)
  const search = dialog.getByLabel('搜索地点')
  const before = (await search.boundingBox())!
  const scroll = await dialog.locator('.modal-body').evaluate((el) => {
    el.scrollTop = 80
    return el.scrollTop
  })
  expect(scroll).toBeGreaterThan(0)
  expect(await search.boundingBox()).toEqual(before)
  const list = (await dialog.locator('.modal-body').boundingBox())!
  expect(list.y).toBeGreaterThan(before.y + before.height)
  await expect(dialog.locator('.modal-toolbar')).toHaveCSS('background-color', 'rgb(255, 255, 255)')
  async function pull(distance: number) {
    await page.mouse.move(195, box.y + 12)
    await page.mouse.down()
    await page.mouse.move(195, box.y + 12 + distance, { steps: 6 })
    const shift = (await dialog.boundingBox())!.y - box.y
    expect(shift).toBeGreaterThan(0)
    expect(shift).toBeLessThan(distance * 0.8)
    await page.mouse.up()
    return shift
  }
  const short = await pull(40)
  await settle()
  expect(await dialog.boundingBox()).toEqual(box)
  const medium = await pull(80)
  expect(medium).toBeGreaterThan(short)
  expect(medium).toBeLessThan(short * 2)
  await settle()
  expect(await dialog.boundingBox()).toEqual(box)
  await pull(140)
  await expect(dialog).toHaveCount(0)
  await expect(open).toBeFocused()
  await open.click()
  await settle()
  await page.mouse.click(20, 25)
  await expect(dialog).toHaveCount(0)
})

test('桌面弹窗居中，系统减少动态效果时禁用过渡', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.setViewportSize({ width: 1280, height: 900 })
  await page.goto('/')
  await expect(page.locator('.hero')).toBeVisible()
  await page.getByRole('button', { name: '火烧云指数说明' }).click()
  const dialog = page.locator('dialog')
  await expect(dialog).toBeVisible()
  expect(await dialog.evaluate((el) => el.getAnimations().length)).toBe(0)
  const box = (await dialog.boundingBox())!
  expect(box.y + box.height / 2).toBeCloseTo(450, 0)
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
})

touchTest('手机指标说明图标按住及关闭弹窗后保持透明', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  const icon = page.getByRole('button', { name: '火烧云指数说明' })
  await expect(icon).toBeVisible()
  await icon.hover()
  await page.mouse.down()
  await expect(icon).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
  await page.mouse.up()
  await page.getByRole('button', { name: '关闭' }).tap()
  await expect(page.locator('dialog')).toHaveCount(0)
  await expect(icon).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
})

for (const width of [390, 1280]) {
  test('鼠标设备保持居中缩放和卡片内输入 ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 860 })
    await page.goto('/')
    await expect(page.locator('.hero')).toBeVisible()
    const icon = page.getByRole('button', { name: '火烧云指数说明' })
    await icon.hover()
    await expect(icon).toHaveCSS('background-color', 'rgba(56, 35, 12, 0.05)')
    await page.evaluate(() => {
      document.addEventListener('transitionrun', (e) => {
        if (!(e.target instanceof HTMLDialogElement) || e.propertyName !== 'transform') return
        const transform = getComputedStyle(e.target).transform
        const m = new DOMMatrixReadOnly(transform)
        if (m.a < 1 && m.m42 === 0) document.body.dataset.scaled = 'yes'
      })
    })
    await icon.click()
    const dialog = page.getByRole('dialog')
    await expect(dialog).toBeVisible()
    await expect(page.locator('body')).toHaveAttribute('data-scaled', 'yes')
    await dialog.evaluate((el) => Promise.all(el.getAnimations().map((a) => a.finished)))
    const box = (await dialog.boundingBox())!
    expect(box.y + box.height / 2).toBeCloseTo(430, 0)
    expect(box.x + box.width / 2).toBeCloseTo(width / 2, 0)
    await expect(dialog.locator('.modal-head')).toHaveCSS('touch-action', 'auto')
    await page.keyboard.press('Escape')
    await expect(page.locator('dialog')).toHaveCount(0)
    const input = page.getByLabel('询问拍摄助手')
    await input.fill('明天天气如何')
    await page.setViewportSize({ width, height: 460 })
    await page.evaluate(
      () =>
        new Promise<void>((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
        ),
    )
    await expect(page.locator('.assistant .ask')).toHaveCSS('position', 'static')
    await expect(input).toHaveValue('明天天气如何')
  })
}
