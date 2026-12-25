<script setup lang="ts">
// 等原生弹窗和遮罩淡出后再退出顶层，保留浏览器的焦点恢复和背景锁定。
/**
 * 等原生弹窗离开顶层后通知 Vue 移除节点。
 * @param el 过渡组件交出的原生 dialog 元素
 * @param done Vue 提供的过渡结束回调
 */
async function leave(el: Element, done: () => void) {
  const dialog = el as HTMLDialogElement
  dialog.inert = true
  dialog.removeAttribute('data-dragging')
  dialog.classList.remove('modal-visible')
  // 切换系统动效设置或中途取消动画会让 finished 拒绝，仍需执行关闭和清理。
  await Promise.allSettled(dialog.getAnimations().map((animation) => animation.finished))
  dialog.close()
  done()
}
</script>
<template>
  <Transition :css="false" @leave="leave"><slot /></Transition>
</template>
