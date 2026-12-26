<script setup lang="ts">
import { ArrowUpRight } from 'lucide-vue-next'
import type { TraceStep } from '../../api'
import type { SavedTurn } from '../../stores/conversationStore'
import AnswerTrace from './AnswerTrace.vue'

// 正在生成或中断的消息只在当前面板展示，完成后才写入历史。
export interface PendingTurn {
  question: string
  at: number
  result: null
  trace: TraceStep[]
  // 临时拼接的正文。生成完成后用服务端的完整 answer 替换。
  partial: string
  error: string
}
defineProps<{ turn: SavedTurn | PendingTurn; snapshot: string; source?: string | null }>()
</script>

<template>
  <article>
    <div class="when" v-if="turn.result && turn.snapshot !== snapshot">
      旧预报 · {{ turn.fetched.slice(5, 16).replace('T', ' ') }} 获取
    </div>
    <div class="when" v-else-if="turn.result && turn.forecast_model !== source">
      {{ turn.forecast_model ?? '旧版' }} 预报
    </div>
    <p class="prompt">{{ turn.question }}</p>
    <AnswerTrace
      :rows="turn.result ? turn.result.trace : turn.trace"
      :elapsed="turn.result?.elapsed_ms"
      :mode="turn.result?.mode"
      :tokens="turn.result?.tokens"
      :failed="!turn.result && !!turn.error"
    />
    <template v-if="turn.result">
      <p class="answer" v-for="(line, i) in turn.result.answer" :key="i">{{ line }}</p>
      <div class="sources" v-if="turn.result.card?.sources.length">
        <template v-for="source in turn.result.card.sources" :key="source.url">
          <a v-if="source.url?.startsWith('https://')" :href="source.url" target="_blank" rel="noopener">
            {{ turn.result.card.id }} · {{ source.title }} <ArrowUpRight :size="13" />
          </a>
        </template>
      </div>
    </template>
    <p v-else-if="turn.error" class="failure" role="alert">{{ turn.error }}</p>
    <p v-else-if="turn.partial" class="answer">{{ turn.partial }}</p>
  </article>
</template>
<style scoped>
article + article {
  margin-top: 19px;
}
.when {
  color: #915339;
  text-align: center;
  font-size: 12px;
  margin: 0 0 10px;
}
.prompt {
  width: fit-content;
  max-width: 88%;
  margin: 0 0 7px auto;
  background: #f2f1f0;
  border-radius: 18px;
  padding: 8px 14px;
  white-space: pre-wrap;
  line-height: 1.6;
}
.answer {
  margin-top: 4px;
  white-space: pre-wrap;
}
.answer + .answer {
  margin-top: 9px;
}
.failure {
  color: #9f4327;
}
.sources {
  display: grid;
  justify-items: start;
  gap: 4px;
  margin-top: 9px;
}
.sources a {
  font-size: 12px;
  line-height: 1.55;
  color: #88604c;
}
@media (hover: hover) and (pointer: fine) {
  .sources a:hover {
    text-decoration: underline;
    text-underline-offset: 3px;
  }
}
.sources svg {
  vertical-align: -2px;
}
</style>
