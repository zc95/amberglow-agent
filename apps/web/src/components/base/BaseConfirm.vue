<script setup lang="ts">
import { onMounted, ref, useId } from 'vue'
import BaseModalTransition from './BaseModalTransition.vue'

defineProps<{ title: string; action: string }>()
const emit = defineEmits<{ confirm: []; cancel: [] }>()
const dialog = ref<HTMLDialogElement>()
const titleId = useId()
const descriptionId = useId()
// 等关闭动画完成后再通知调用方，避免先销毁触发按钮导致焦点丢失。
const decision = ref<'confirm' | 'cancel'>()

onMounted(() => {
  const el = dialog.value!
  el.showModal()
  // 先让浏览器计算初始样式，再切换可见类，确保入场过渡有明确起点。
  el.getBoundingClientRect()
  el.classList.add('modal-visible')
})

/** 等关闭动画结束再按用户决定触发确认或取消事件。 */
function finish() {
  if (decision.value === 'confirm') emit('confirm')
  else emit('cancel')
}
</script>
<template>
  <Teleport to="body">
    <BaseModalTransition @after-leave="finish">
      <dialog
        v-if="!decision"
        ref="dialog"
        role="alertdialog"
        class="confirm-dialog"
        @keydown.tab="dialog?.classList.add('keyboard')"
        @pointerdown="dialog?.classList.remove('keyboard')"
        :aria-labelledby="titleId"
        :aria-describedby="descriptionId"
        @cancel.prevent="decision = 'cancel'"
        @click.self="decision = 'cancel'"
      >
        <div class="message">
          <h2 :id="titleId">{{ title }}</h2>
          <p :id="descriptionId"><slot /></p>
        </div>
        <div class="two buttons">
          <button type="button" class="secondary" autofocus @click="decision = 'cancel'">取消</button>
          <button type="button" class="primary" @click="decision = 'confirm'">{{ action }}</button>
        </div>
      </dialog>
    </BaseModalTransition>
  </Teleport>
</template>
<style scoped>
.confirm-dialog {
  width: min(340px, 100vw - 40px);
  border-radius: 18px;
  text-align: center;
}
.message {
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 24px 20px 0;
}
h2 {
  font-size: 18px;
  font-weight: 600;
  line-height: 1.4;
}
p {
  margin-top: 10px;
  color: #62616b;
  font-size: 14px;
  line-height: 1.65;
  text-wrap: balance;
}
p :slotted(span) {
  display: inline-block;
}
.buttons {
  flex: none;
  gap: 10px;
  padding: 20px;
}
.buttons button {
  padding-inline: 6px;
}
.secondary {
  border-color: var(--border);
}
.buttons .primary {
  color: #ce2544;
  background: #fff0f2;
  box-shadow: none;
}
.buttons button:focus-visible {
  outline: none;
}
.keyboard .buttons button:focus-visible {
  outline: 2px solid #78869a;
  outline-offset: -3px;
}
@media (hover: hover) and (pointer: fine) {
  .buttons .primary:hover:not(:disabled) {
    background: #ffe1e6;
    color: #b41a37;
  }
}
@media (pointer: coarse) and (max-width: 780px),
  (pointer: coarse) and (max-width: 1020px) and (max-height: 540px) {
  .confirm-dialog {
    width: min(292px, 100vw - 40px);
    border-radius: 20px;
  }
  .message {
    padding: 22px 18px 19px;
  }
  h2 {
    font-size: 17px;
  }
  p {
    margin-top: 7px;
    line-height: 1.5;
    color: #686872;
  }
  .buttons {
    gap: 0;
    padding: 0;
    border-top: 1px solid #e8e8ed;
  }
  .buttons button {
    min-height: 50px;
    border: none;
    border-radius: 0;
    background: transparent;
    font-size: 16px;
    font-weight: 500;
  }
  .buttons .primary {
    background: transparent;
    border-left: 1px solid #e8e8ed;
    color: #de2446;
  }
  .buttons button:active {
    background: #f4f4f7;
  }
}
</style>
