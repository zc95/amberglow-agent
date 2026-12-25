<script setup lang="ts">
// 等原生弹窗和遮罩淡出后再退出顶层，保留浏览器的焦点恢复和背景锁定。
async function leave(el: Element, done: () => void) {
  const dialog = el as HTMLDialogElement
  dialog.inert = true
  dialog.removeAttribute('data-dragging')
  dialog.classList.remove('modal-visible')
  await Promise.allSettled(dialog.getAnimations().map((animation) => animation.finished))
  dialog.close()
  done()
}
</script>
<template>
  <Transition :css="false" @leave="leave"><slot /></Transition>
</template>
