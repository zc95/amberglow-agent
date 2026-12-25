import { nextTick, onBeforeUnmount, ref, type Ref } from 'vue'

// 输入框始终留在卡片内。先让浏览器处理键盘和焦点滚动，只补偿仍被遮挡的距离。
/**
 * 让输入表单在键盘上方保持可见，返回键盘状态、补白高度和焦点处理函数。
 * @param form 表单容器的模板引用，挂载前和卸载后可能为空
 */
export function useMobileKeyboard(form: Ref<HTMLElement | undefined>) {
  // 是否判断为软键盘弹出。输入框获得焦点时也可能使用外接键盘。
  const keyboardOpen = ref(false)
  // 页面剩余滚动距离不足时，临时补在表单外的高度，单位为 CSS 像素。
  const extraSpace = ref(0)
  // 视觉视口指屏幕真正可见的区域，键盘出现时布局视口可能保持原高度。
  const viewport = window.visualViewport
  // 两组条件分别覆盖窄屏和低高度横屏，都要求主要输入设备为粗指针。
  const mobile = matchMedia(
    '(pointer: coarse) and (max-width: 780px), (pointer: coarse) and (max-width: 1020px) and (max-height: 540px)',
  )
  // 记录聚焦时的宽高，用宽度变化区分转屏与键盘挤压。
  let initialHeight = 0
  let initialWidth = 0
  // 复用计时器，避免上一次滚动或失焦清理在重新聚焦后执行。
  let timer = 0
  // 输入内容换行也会改变表单高度，需要重新检查底部是否可见。
  let observer: ResizeObserver | undefined
  let focused = false

  /** 根据视口高度变化估计键盘状态，不能仅凭焦点判断。 */
  function hasKeyboard() {
    // 不同浏览器对键盘挤压的处理不同，取较大的布局高度作为参考。
    const layout = Math.max(document.documentElement.clientHeight, innerHeight)
    // 旋转屏幕后重建高度基准，避免把横屏时的可视高度下降误判为键盘弹出。
    if (initialWidth !== innerWidth) {
      initialHeight = layout
      initialWidth = innerWidth
    }
    return (
      // 仅在移动布局、接近原始缩放比例且高度损失至少 100 像素时判为键盘。
      mobile.matches &&
      (viewport?.scale ?? 1) <= 1.05 &&
      Math.max(initialHeight, layout) - (viewport?.height ?? innerHeight) >= 100
    )
  }

  /** 测量表单是否被键盘遮挡，并滚动最小必要距离。 */
  async function reveal() {
    // ||防抖等待期间可能已失焦或卸载，读尺寸前重新确认表单仍在。
    if (!focused || !form.value) return
    keyboardOpen.value = hasKeyboard()
    if (!keyboardOpen.value) {
      extraSpace.value = 0
      return
    }
    // 视觉视口可能被浏览器向下平移，加上偏移后才能与 DOM 矩形直接比较。
    const edge = viewport ? viewport.offsetTop + viewport.height : innerHeight
    const bottom = form.value.getBoundingClientRect().bottom
    if (bottom <= edge) return
    // 只补偿被遮住的部分，额外留 12 像素空隙，并向上取整避免边缘被裁掉。
    const shift = Math.ceil(bottom - edge + 12)
    // 页面接近末尾时，按需增加可滚动距离，不改变卡片和对话区的内部布局。
    const remaining =
      document.documentElement.scrollHeight - document.documentElement.clientHeight - scrollY
    if (shift > remaining) {
      extraSpace.value += Math.ceil(shift - remaining)
      // 等 Vue 将补白写进 DOM，否则浏览器会按旧页面高度截断滚动距离。
      await nextTick()
    }
    // 等待渲染时可能已失焦。一次性滚动，避免和系统键盘动画叠加。
    if (focused) window.scrollBy({ top: shift, behavior: 'instant' })
  }

  /** 监听窗口、视觉视口和表单尺寸变化，合并同一轮布局调整。 */
  function resize() {
    // 失焦后继续观察收起动画，直到可见高度恢复再清理。
    if (!focused) {
      if (!hasKeyboard()) stop()
      return
    }
    if (hasKeyboard()) keyboardOpen.value = true
    clearTimeout(timer)
    // 合并输入法动画期间连续的尺寸事件，稳定 120 毫秒后再测量。
    timer = window.setTimeout(reveal, 120)
  }

  /** 聚焦后记录尺寸基准并开始观察键盘。 */
  function focus() {
    // 桌面端保留原生聚焦行为，不注册额外的尺寸监听。
    if (!mobile.matches) return
    stop()
    focused = true
    initialHeight = innerHeight
    initialWidth = innerWidth
    // 同时覆盖只改变视觉视口的浏览器，以及直接调整窗口高度的浏览器。
    viewport?.addEventListener('resize', resize)
    window.addEventListener('resize', resize)
    observer = new ResizeObserver(resize)
    if (form.value) observer.observe(form.value)
    resize()
  }

  // 失焦、再次聚焦和组件卸载共用清理流程，避免重复绑定监听器。
  function stop() {
    focused = false
    clearTimeout(timer)
    viewport?.removeEventListener('resize', resize)
    window.removeEventListener('resize', resize)
    observer?.disconnect()
    keyboardOpen.value = false
    extraSpace.value = 0
  }

  // 先阻止待执行的滚动。若浏览器没有发出最后一次尺寸事件，450 毫秒后兜底清理。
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
