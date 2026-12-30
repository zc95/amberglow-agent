<script lang="ts">
// 普通 script 在模块加载时执行一次，所有对话气泡共用一个解析器。
import MarkdownIt from 'markdown-it'

// 模型输出和浏览器历史都按不可信文本处理。禁止原始 HTML、外部图片和跳转链接。
// 知识来源仍由下方独立的 sources 区域展示，正文只负责文字排版。
const markdown = new MarkdownIt({
  html: false,
  linkify: false,
  // 兼容旧版按行保存的回答，单个换行也在页面上换行。
  breaks: true,
}).disable(['image', 'link', 'autolink', 'reference'])

// 先由 Markdown 渲染器转义原文。只有本轮验证通过的纯数字能生成按钮。
const renderText = markdown.renderer.rules.text!
markdown.renderer.rules.text = (tokens, index, options, env, renderer) =>
  renderText(tokens, index, options, env, renderer).replace(/【([0-9]+)】/g, (marker, id) =>
    env?.numbers instanceof Set && env.numbers.has(Number(id))
      ? `<button type="button" data-source="${id}" aria-label="查看引用 ${id}">${id}</button>`
      : marker,
  )
</script>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowUpRight } from 'lucide-vue-next'
import type { TraceStep } from '../../api'
import type { SavedTurn } from '../../stores/conversationStore'
import { resolveCards } from './cards'
import AnswerTrace from './AnswerTrace.vue'
import AnswerSources from './AnswerSources.vue'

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
const props = defineProps<{
  turn: SavedTurn | PendingTurn
  snapshot: string
  source?: string | null
}>()

// 加粗标记和列表可能跨多个 SSE 片段。每次解析当前累积的全文，不能单独解析每个片段。
// computed 只在对应回答变化时重新计算，已有的历史回答不会随新消息反复解析。
const answerHtml = computed(() => {
  const turn = props.turn
  const text = turn.result ? turn.result.answer.join('\n') : turn.partial
  const numbers = new Set(turn.result?.citations?.map((source) => source.number))
  // 编号可能跨多个增量片段，等最终回答校验后再展示。
  return markdown.render(turn.result ? text : text.replace(/【[0-9]+】|【[0-9]*$/g, ''), { numbers })
})
const cards = computed(() => resolveCards(props.turn.result?.components))
const sources = ref<InstanceType<typeof AnswerSources>>()
function openSource(event: MouseEvent) {
  const target = event.target
  if (target instanceof HTMLButtonElement && target.dataset.source)
    sources.value?.open(Number(target.dataset.source))
}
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
      :citation-count="turn.result?.citations?.length"
      :failed="!turn.result && !!turn.error"
    />
    <p v-if="!turn.result && turn.error" class="failure" role="alert">{{ turn.error }}</p>
    <!-- 只有经过上方解析器处理的回答才使用 v-html，问题和错误提示始终用文本插值。 -->
    <div v-else-if="answerHtml" class="answer" @click="openSource" v-html="answerHtml"></div>
    <component
      v-for="card in cards"
      :key="card.key"
      :is="card.component"
      :data="card.data"
      :snapshot="turn.result ? turn.snapshot : ''"
    />
    <slot />
    <AnswerSources v-if="turn.result?.citations?.length" ref="sources" :items="turn.result.citations" />
    <div class="sources" v-if="turn.result?.card?.sources.length">
      <template v-for="source in turn.result.card.sources" :key="source.url">
        <a v-if="source.url?.startsWith('https://')" :href="source.url" target="_blank" rel="noopener">
          {{ turn.result.card.id }} · {{ source.title }} <ArrowUpRight :size="13" />
        </a>
      </template>
    </div>
  </article>
</template>
<style scoped>
article + article {
  margin-top: 24px;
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
  background: #f3f3f4;
  border-radius: var(--radius-inset);
  padding: 8px 14px;
  white-space: pre-wrap;
  line-height: 1.6;
}
.answer {
  margin-top: 4px;
  min-width: 0;
}
/* v-html 生成的节点不带 Vue 的作用域属性，用 :deep 仅调整回答内部的排版。 */
.answer :deep(:is(p, ul, ol, blockquote, pre, h1, h2, h3, h4, h5, h6)) {
  margin: 0;
}
.answer :deep(> * + *),
.answer :deep(li > * + *) {
  margin-top: 10px;
}
.answer :deep(li + li) {
  margin-top: 6px;
}
.answer :deep(:is(ol, ul)) {
  padding-left: 1.5em;
}
.answer :deep(:is(h1, h2, h3, h4, h5, h6)) {
  font-size: 1.07em;
  font-weight: 630;
  line-height: 1.5;
}
.answer :deep(> * + :is(h1, h2, h3, h4, h5, h6)) {
  margin-top: 18px;
}
.answer :deep(:is(h1, h2, h3, h4, h5, h6) + *) {
  margin-top: 5px;
}
.answer :deep(li::marker) {
  color: var(--muted);
}
.answer :deep(blockquote) {
  border-left: 3px solid var(--border);
  padding-left: 10px;
  color: var(--muted);
}
/* 长代码和表格在自身区域横向滚动，避免把手机上的对话框撑宽。 */
.answer :deep(:is(pre, table)) {
  display: block;
  max-width: 100%;
  overflow-x: auto;
}
.answer :deep(:is(th, td)) {
  padding: 4px 8px;
  border-bottom: 1px solid var(--border);
  white-space: nowrap;
}
.answer :deep(button[data-source]) {
  display: inline-grid;
  place-items: center;
  vertical-align: 0.15em;
  background: #f8eee8;
  color: var(--accent-ink);
  font-size: 12px;
  line-height: 1;
  min-width: 20px;
  height: 20px;
  padding: 0 4px;
  margin: 0 2px;
  border-radius: var(--radius-tag);
  font-weight: 600;
  cursor: pointer;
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
