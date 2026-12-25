<script setup lang="ts">
import { onMounted, ref, useId } from 'vue'
import { X } from 'lucide-vue-next'
defineProps<{ title: string; loading?: boolean }>()
const emit = defineEmits<{ close: [] }>()
const el = ref<HTMLDialogElement>()
const titleId = useId()
onMounted(() => {
  const dialog = el.value!
  dialog.showModal()
  // 先应用打开时的初始样式，使 Safari 也能从隐藏状态平滑过渡。
  dialog.getBoundingClientRect()
  dialog.classList.add('modal-visible')
})

// 仅标题栏接管手势，正文交给原生滚动、输入框和地图。
let drag: { pointer: number; start: number; threshold: number } | undefined

/**
 * 将手指的真实位移转换为弹窗的视觉位移。
 * @param travel 当前纵坐标减起点纵坐标，向下为正，单位为像素
 */
function resistedDistance(travel: number) {
  // 忽略轻触时的抖动，随后逐渐增大阻力，避免弹窗和手指等距滑动。
  const distance = Math.max(0, travel - 4)
  return (0.8 * distance) / (1 + distance / 280)
}

/**
 * 仅允许从支持拖拽的标题栏发起手势。
 * @param event 按下事件，用于记录主指针编号与起点
 */
function startDrag(event: PointerEvent) {
  const head = event.currentTarget as HTMLElement
  if (
    !event.isPrimary ||
    event.button !== 0 ||
    drag ||
    (event.target as HTMLElement).closest('button') ||
    getComputedStyle(head).touchAction !== 'none'
  )
    return
  // 指针移出标题栏后仍能收到同一手势的移动和结束事件。
  head.setPointerCapture(event.pointerId)
  const dialog = el.value!
  drag = {
    pointer: event.pointerId,
    start: event.clientY,
    // 按手指的真实行程判断是否关闭，短弹窗也需明确的下拉动作。
    threshold: Math.min(120, Math.max(88, dialog.offsetHeight * 0.2)),
  }
  dialog.setAttribute('data-dragging', '')
}
/**
 * 实时写入弹窗下移距离。
 * @param event 移动事件，只响应发起拖拽的指针
 */
function moveDrag(event: PointerEvent) {
  if (drag?.pointer !== event.pointerId) return
  el.value!.style.setProperty('--drag-y', resistedDistance(event.clientY - drag.start) + 'px')
}
/**
 * 判断关闭或回弹并释放当前手势。
 * @param event 抬起、取消或失去捕获时的指针事件
 */
function endDrag(event: PointerEvent) {
  if (drag?.pointer !== event.pointerId) return
  // 关闭阈值按手指实际行程判断。指针被系统取消时让弹窗回弹。
  const dismiss = event.type === 'pointerup' && event.clientY - drag.start >= drag.threshold
  drag = undefined
  const dialog = el.value
  if (!dialog) return
  dialog.removeAttribute('data-dragging')
  if (dismiss) emit('close')
  else dialog.style.removeProperty('--drag-y')
}
</script>
<template>
  <dialog
    ref="el"
    :class="loading ? 'modal-loading' : 'modal-content'"
    :aria-labelledby="titleId"
    @cancel.prevent="emit('close')"
    @click.self="emit('close')"
  >
    <div
      class="modal-head between"
      @pointerdown="startDrag"
      @pointermove="moveDrag"
      @pointerup="endDrag"
      @pointercancel="endDrag"
      @lostpointercapture="endDrag"
    >
      <h2 :id="titleId" tabindex="-1" autofocus>{{ title }}</h2>
      <button type="button" class="icon modal-close" aria-label="关闭" @click="emit('close')">
        <X :size="20" />
      </button>
    </div>
    <div v-if="$slots.toolbar" class="modal-toolbar"><slot name="toolbar" /></div>
    <div class="modal-body"><slot /></div>
    <div v-if="$slots.actions" class="modal-actions"><slot name="actions" /></div>
  </dialog>
</template>
