<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ArrowUpRight, ChevronDown, RefreshCw } from 'lucide-vue-next'
import type { QuestionExample } from '../../api'
import { batchSize, choicesFor, drawBatch, firstBatch } from '../../utils/assistant/exampleBatches'

const props = defineProps<{
  examples: QuestionExample[]
  disabled: boolean
}>()
const emit = defineEmits<{ ask: [question: string] }>()
const expanded = ref(true)
const choices = computed(() => choicesFor(props.examples))
const round = ref(firstBatch(choices.value))
// 一次只抽取一批，当前轮次耗尽后才允许重新使用已展示的示例。
/** 用尽本轮剩余示例后再回到首批。 */
function next() {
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
        <RefreshCw :key="round.batch[0]?.text" :size="13" />换一批
      </button>
    </div>
    <div v-if="expanded" class="questions" aria-live="polite" aria-atomic="true">
      <button
        v-for="item in round.batch"
        :key="item.text"
        :disabled="disabled"
        :aria-label="item.text"
        type="button"
        @click="emit('ask', item.text)"
      >
        <span class="tag">{{ item.label }}</span>
        <span class="question">{{ item.text }}</span>
        <ArrowUpRight :size="15" />
      </button>
    </div>
  </div>
</template>
<style scoped>
.examples {
  margin: 0 0 8px;
}
.example-head {
  font-size: 12px;
  color: var(--muted);
}
.example-head button {
  min-height: 34px;
  gap: 4px;
}
.toggle svg {
  transition: transform 160ms ease;
}
.toggle[aria-expanded='true'] svg {
  transform: rotate(180deg);
}
.swap {
  color: var(--accent);
  padding-left: 12px;
}
.questions {
  display: grid;
  gap: 6px;
  margin: 2px 0 6px;
}
.questions button {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 11px;
  min-height: 43px;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: #ffffffb8;
  font-size: 14px;
  text-align: left;
}
.questions svg {
  flex-shrink: 0;
  color: #948e8b;
}
.tag {
  background: #f9eee7;
  color: #964626;
  padding: 2px 7px;
  font-size: 12px;
  font-weight: 500;
  border-radius: 6px;
  white-space: nowrap;
}
.question {
  flex: 1;
  overflow-wrap: anywhere;
}
@media (hover: hover) {
  .questions button:hover:not(:disabled) {
    background: #fff8f3;
    border-color: #ebcbb9;
  }
  .toggle:hover {
    color: var(--ink);
  }
}
@media (max-width: 370px) {
  .questions button {
    gap: 6px;
    font-size: 13px;
    padding: 8px;
  }
}
@media (prefers-reduced-motion: no-preference) {
  .swap svg {
    animation: rotate 300ms ease-out;
  }
  .questions button {
    animation: appear 190ms ease-out;
  }
}
@keyframes rotate {
  from {
    transform: rotate(-160deg);
  }
}
@keyframes appear {
  from {
    opacity: 0.5;
    transform: translateY(2px);
  }
}
</style>
