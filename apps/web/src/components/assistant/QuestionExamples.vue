<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ChevronDown, RefreshCw } from 'lucide-vue-next'
import type { QuestionExample } from '../../api'
import { batchSize, choicesFor, drawBatch, firstBatch } from '../../utils/assistant/exampleBatches'

const props = defineProps<{
  examples: QuestionExample[]
  disabled: boolean
}>()
const emit = defineEmits<{ ask: [question: string] }>()
const expanded = ref(true)
// 每次点击累加半圈，快速连点时图标从当前位置继续顺时针转动。
const rotation = ref(0)
const choices = computed(() => choicesFor(props.examples))
const round = ref(firstBatch(choices.value))
// 一次只抽取一批，当前轮次耗尽后才允许重新使用已展示的示例。
/** 用尽本轮剩余示例后再回到首批。 */
function next() {
  rotation.value += 180
  const { remaining } = round.value
  round.value = remaining.length ? drawBatch(remaining) : firstBatch(choices.value)
}
// 城市或场次改变后重置这一轮，避免继续展示上一地点的提问。
watch(choices, () => {
  round.value = firstBatch(choices.value)
})
</script>
<template>
  <div v-if="round.batch.length" class="examples">
    <div class="between example-head">
      <button type="button" class="row toggle" :aria-expanded="expanded" @click="expanded = !expanded">
        提问示例 <ChevronDown :size="14" />
      </button>
      <button v-if="expanded && choices.length > batchSize" type="button" class="row swap" @click="next">
        <RefreshCw
          :size="14"
          :style="{ transform: `rotate(${rotation}deg)` }"
          aria-hidden="true"
        />换一批
      </button>
    </div>
    <div v-if="expanded" class="questions" aria-live="polite" aria-atomic="true">
      <button
        v-for="item in round.batch"
        :key="item.text"
        :disabled="disabled"
        :aria-label="item.text"
        :aria-description="item.label"
        type="button"
        @click="emit('ask', item.text)"
      >
        <span class="tag" :data-label="item.label">{{ item.label }}</span>
        <span>{{ item.text }}</span>
      </button>
    </div>
  </div>
</template>
<style scoped>
.examples {
  margin-bottom: 16px;
}
.example-head {
  font-size: 13px;
  color: var(--muted);
}
.example-head button {
  min-height: 36px;
  gap: 5px;
}
.toggle {
  color: #464751;
  font-weight: 500;
}
.toggle svg {
  transition: transform 160ms ease;
}
.toggle[aria-expanded='true'] svg {
  transform: rotate(180deg);
}
.swap {
  padding-left: 12px;
}
@media (prefers-reduced-motion: no-preference) {
  .swap svg {
    transition: transform 250ms ease-out;
  }
}
.questions {
  display: grid;
  margin-inline: -10px;
}
.questions button {
  /* 分类独占一列，长问题换行后仍与正文首行对齐。 */
  display: grid;
  grid-template-columns: 38px minmax(0, 1fr);
  column-gap: 10px;
  align-items: baseline;
  min-height: 40px;
  padding: 7px 10px;
  border-radius: var(--radius-control);
  font-size: 15px;
  line-height: 1.6;
  text-align: left;
  overflow-wrap: anywhere;
}
.tag {
  color: #555966;
  background: #f0f1f4;
  border-radius: var(--radius-tag);
  font-size: 12px;
  font-weight: 500;
  text-align: center;
  line-height: 22px;
}
/* 颜色跟随分类，换一批时不会因行序变化而改变。新增分类默认使用灰色。 */
.tag[data-label='气象'] {
  color: #3d6289;
  background: #ecf3fa;
}
.tag:is([data-label='周边'], [data-label='机位']) {
  color: #336d60;
  background: #eaf5f1;
}
.tag:is([data-label='参数'], [data-label='拍摄'], [data-label='器材']) {
  color: #90532f;
  background: #fbf0e7;
}
.questions button:active:not(:disabled),
.questions button:focus-visible {
  background: #f4f4f5;
}
@media (hover: hover) and (pointer: fine) {
  .example-head button:hover:not(:disabled),
  .questions button:hover:not(:disabled) {
    color: var(--ink);
  }
  .questions button:hover:not(:disabled) {
    background: #f5f5f6;
  }
}
</style>
