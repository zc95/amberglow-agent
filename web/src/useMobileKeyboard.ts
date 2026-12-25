import { nextTick, onBeforeUnmount, ref, type Ref } from 'vue'

// 输入框始终留在卡片内。先让浏览器处理键盘和焦点滚动，只补偿仍被遮挡的距离。
export function useMobileKeyboard(form: Ref<HTMLElement | undefined>) {
  const keyboardOpen = ref(false)
  const extraSpace = ref(0)
  const viewport = window.visualViewport
  const mobile = matchMedia(
    '(pointer: coarse) and (max-width: 780px), (pointer: coarse) and (max-width: 1020px) and (max-height: 540px)',
  )
  let initialHeight = 0
  let initialWidth = 0
  let timer = 0
  let observer: ResizeObserver | undefined
  let focused = false

  function hasKeyboard() {
    const layout = Math.max(document.documentElement.clientHeight, innerHeight)
    if (initialWidth !== innerWidth) {
      initialHeight = layout
      initialWidth = innerWidth
    }
    return (
      mobile.matches &&
      (viewport?.scale ?? 1) <= 1.05 &&
      Math.max(initialHeight, layout) - (viewport?.height ?? innerHeight) >= 100
    )
  }

  async function reveal() {
    if (!focused || !form.value) return
    keyboardOpen.value = hasKeyboard()
    if (!keyboardOpen.value) {
      extraSpace.value = 0
      return
    }
    const edge = viewport ? viewport.offsetTop + viewport.height : innerHeight
    const bottom = form.value.getBoundingClientRect().bottom
    if (bottom <= edge) return
    const shift = Math.ceil(bottom - edge + 12)
    // 页面接近末尾时，按需增加可滚动距离，不改变卡片和对话区的内部布局。
    const remaining =
      document.documentElement.scrollHeight - document.documentElement.clientHeight - scrollY
    if (shift > remaining) {
      extraSpace.value += Math.ceil(shift - remaining)
      await nextTick()
    }
    if (focused) window.scrollBy({ top: shift, behavior: 'instant' })
  }

  function resize() {
    if (!focused) {
      if (!hasKeyboard()) stop()
      return
    }
    if (hasKeyboard()) keyboardOpen.value = true
    clearTimeout(timer)
    timer = window.setTimeout(reveal, 120)
  }

  function focus() {
    if (!mobile.matches) return
    stop()
    focused = true
    initialHeight = innerHeight
    initialWidth = innerWidth
    viewport?.addEventListener('resize', resize)
    window.addEventListener('resize', resize)
    observer = new ResizeObserver(resize)
    if (form.value) observer.observe(form.value)
    resize()
  }

  function stop() {
    focused = false
    clearTimeout(timer)
    viewport?.removeEventListener('resize', resize)
    window.removeEventListener('resize', resize)
    observer?.disconnect()
    keyboardOpen.value = false
    extraSpace.value = 0
  }

  function blur() {
    focused = false
    clearTimeout(timer)
    // 等键盘收回再显示导航，避免关闭动画中短暂悬在键盘上方。
    if (keyboardOpen.value && hasKeyboard()) timer = window.setTimeout(stop, 450)
    else stop()
  }
  onBeforeUnmount(stop)
  return { keyboardOpen, extraSpace, focus, blur }
}
