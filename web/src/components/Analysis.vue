<script setup lang="ts">
import { placeLabel } from '../places'
import { computed, ref, onMounted, onBeforeUnmount, nextTick, watch } from 'vue'
import { Sparkles, ArrowUp, Square, ArrowDown } from 'lucide-vue-next'
import QuestionExamples from './QuestionExamples.vue'
import ConfirmDialog from './ConfirmDialog.vue'
import ChatTurn, { type PendingTurn } from './ChatTurn.vue'
import { useMobileKeyboard } from '../useMobileKeyboard'
import { useConversations } from '../conversations'
import { stream, questionLimit, type QuestionExample, type Forecast } from '../api'
import { eventKey, label, shortDay } from '../time'

const props = defineProps<{
  examples: QuestionExample[]
  event: Forecast
  id: string
  fetched: string
}>()
const chats = useConversations()
const turns = computed(
  () => chats.list.find((x) => eventKey(x.scene) === eventKey(props.event))?.turns ?? [],
)
const currentTurns = computed(() =>
  turns.value.filter((t) => t.snapshot === props.id && t.forecast_model === props.event.forecast_model),
)
const question = ref('')
const confirmingClear = ref(false)
const pending = ref<PendingTurn>()
const progress = computed(() => !!pending.value && !pending.value.error)
const messages = computed(() => (pending.value ? [...turns.value, pending.value] : turns.value))
const thread = ref<HTMLElement>()
const editor = ref<HTMLTextAreaElement>()
const composer = ref<HTMLElement>()
const { keyboardOpen, extraSpace, focus, blur } = useMobileKeyboard(composer)
const away = ref(false)
let controller: AbortController | undefined

function cancel() {
  controller?.abort()
  controller = undefined
  question.value = pending.value?.question ?? ''
  pending.value = undefined
  void nextTick(() => editor.value?.focus({ preventScroll: true }))
}
onBeforeUnmount(() => controller?.abort())
function trackPosition() {
  const el = thread.value
  away.value = !!el && el.scrollHeight - el.scrollTop - el.clientHeight > 48
}
function onToggle(event: Event) {
  const el = thread.value
  const details = event.target
  if (el && details instanceof HTMLDetailsElement && details.open) {
    // 仅滚动对话区，避免展开靠近底部的步骤时把整个预报页带走。
    const hidden = details.getBoundingClientRect().bottom - el.getBoundingClientRect().bottom
    if (hidden > 0) el.scrollTop += Math.min(hidden, details.offsetTop - el.scrollTop)
  }
  trackPosition()
}
function revealLatest() {
  const el = thread.value
  if (!el) return
  const last = el.lastElementChild as HTMLElement | null
  el.scrollTop = last?.offsetTop ?? el.scrollHeight
  trackPosition()
}
function toBottom() {
  if (thread.value) thread.value.scrollTop = thread.value.scrollHeight
}
onMounted(revealLatest)
watch(
  question,
  () => {
    const el = editor.value
    if (!el) return
    el.style.height = 'auto'
    el.style.height = el.scrollHeight + 'px'
  },
  { flush: 'post' },
)

function onEnter(e: KeyboardEvent) {
  if (e.shiftKey || e.isComposing || e.keyCode === 229) return
  e.preventDefault()
  void ask(question.value)
}
async function ask(raw: string) {
  const q = raw.trim()
  if (!q || q.length > questionLimit || progress.value || !props.id) return
  const current = new AbortController()
  controller = current
  const typing = editor.value === document.activeElement
  if (keyboardOpen.value) editor.value?.blur()
  const at = Date.now()
  pending.value = { question: q, at, trace: [], error: '', result: null }
  question.value = ''
  void nextTick(revealLatest)
  try {
    const result = await stream(props.event, props.id, q, currentTurns.value, current.signal, (s) => {
      if (controller === current) pending.value?.trace.push(s)
    })
    if (current.signal.aborted) return
    chats.append(props.event, {
      question: q,
      result,
      snapshot: props.id,
      fetched: props.fetched,
      at,
    })
    pending.value = undefined
  } catch (e) {
    if (!current.signal.aborted && pending.value) {
      pending.value.error = (e as Error).message
      question.value = q
    }
  } finally {
    if (controller === current && !current.signal.aborted) {
      controller = undefined
      // 阅读上文或展开步骤时保留用户的滚动位置。
      const follow = !away.value && !thread.value?.querySelector('article:last-child details[open]')
      await nextTick()
      if (follow) revealLatest()
      else trackPosition()
      if (typing && document.activeElement === document.body && matchMedia('(pointer: fine)').matches)
        editor.value?.focus({ preventScroll: true })
    }
  }
}
function reset() {
  confirmingClear.value = false
  chats.remove(eventKey(props.event))
  pending.value = undefined
  question.value = ''
  away.value = false
}
</script>
<template>
  <section
    class="panel assistant"
    :class="{ 'keyboard-open': keyboardOpen }"
    :style="extraSpace ? { marginBottom: extraSpace + 'px' } : undefined"
  >
    <div class="between">
      <h2 class="row"><Sparkles :size="21" class="accent" />拍摄助手</h2>
      <button v-if="messages.length && !progress" class="clear" @click="confirmingClear = true">
        清空对话
      </button>
    </div>
    <ConfirmDialog
      v-if="confirmingClear"
      title="清空本场对话？"
      action="确认清空"
      @cancel="confirmingClear = false"
      @confirm="reset"
    >
      <span>将删除本场对话和草稿，</span><span>其他场次不受影响。</span>
    </ConfirmDialog>
    <p class="muted">
      {{ placeLabel(event.city) }} · {{ shortDay(event.day) }} {{ label(event) }} ·
      {{ event.forecast_model }}
    </p>
    <div v-if="messages.length" class="thread">
      <div
        ref="thread"
        role="log"
        aria-label="本场对话"
        class="reply"
        @scroll="trackPosition"
        @toggle.capture="onToggle"
      >
        <ChatTurn
          v-for="turn in messages"
          :key="turn.at"
          :turn="turn"
          :snapshot="id"
          :source="event.forecast_model"
        />
        <small v-if="turns.length && !currentTurns.length && !pending">{{
          turns.some((t) => t.snapshot === id)
            ? '模式已切换，追问按当前模式回答。'
            : '预报已更新，追问将使用新数据。'
        }}</small>
      </div>
      <button v-if="away" class="latest" aria-label="滚到最新消息" @click="toBottom">
        <ArrowDown :size="16" />
      </button>
    </div>
    <QuestionExamples v-else-if="id" :examples="examples" :disabled="!!question.trim()" @ask="ask" />
    <form ref="composer" class="ask" @submit.prevent="ask(question)">
      <textarea
        ref="editor"
        aria-label="询问拍摄助手"
        v-model="question"
        rows="1"
        :maxlength="questionLimit"
        enterkeyhint="send"
        :disabled="!id || progress"
        @focus="focus"
        @blur="blur"
        @keydown.enter="onEnter"
        :placeholder="
          !id ? '气象数据暂不可用' : messages.length ? '继续追问…' : '问预报、拍摄技巧或后期…'
        "
      />
      <small class="count" v-if="question.length >= questionLimit - 20" aria-live="polite"
        >{{ question.length }}/{{ questionLimit }}</small
      >
      <button v-if="progress" type="button" aria-label="停止分析" @click="cancel">
        <Square :size="13" fill="currentColor" />
      </button>
      <button
        v-else
        type="submit"
        @mousedown="keyboardOpen && $event.preventDefault()"
        aria-label="发送问题"
        :disabled="!question.trim() || question.length > questionLimit || !id"
      >
        <ArrowUp :size="19" />
      </button>
    </form>
    <small class="ai-note">{{
      chats.temporary
        ? '浏览器存储不可用，对话仅在本页保留。'
        : '对话保存在本机。DeepSeek 可读取最近 3 轮问答摘要。'
    }}</small>
  </section>
</template>
<style scoped>
.clear,
.muted {
  color: var(--muted);
  font-size: 12px;
}
.clear {
  padding: 4px 0;
}
@media (hover: hover) and (pointer: fine) {
  .clear:hover {
    color: var(--accent);
  }
}
.thread {
  margin: 3px 0 15px;
  position: relative;
  min-width: 0;
}
.reply {
  position: relative;
  min-height: min(178px, 28dvh);
  max-height: min(440px, 52dvh);
  padding: 3px 4px;
  font-size: 14px;
  line-height: 1.75;
  overflow-wrap: anywhere;
  overflow: auto;
  scrollbar-width: thin;
  scrollbar-color: #d9d6d3 transparent;
}
.reply small {
  display: block;
  margin-top: 10px;
}
.reply:has(details[open]) + .latest {
  display: none;
}
.latest {
  position: absolute;
  bottom: 4px;
  left: 50%;
  transform: translateX(-50%);
  display: grid;
  place-items: center;
  width: 32px;
  height: 32px;
  border: 1px solid var(--border);
  border-radius: 50%;
  background: white;
  box-shadow: 0 2px 7px #30282014;
}
.ask {
  margin-top: auto;
  display: flex;
  align-items: flex-end;
  border: 1px solid #dedbd8;
  border-radius: 23px;
  background: white;
  box-shadow: 0 2px 6px #38230c07;
  padding: 6px 7px 6px 16px;
  gap: 8px;
}
.ask:focus-within {
  border-color: #b8b2ad;
  box-shadow: 0 2px 8px #38230c10;
}
textarea {
  align-self: center;
  min-width: 0;
  flex: 1;
  padding: 0;
  resize: none;
  font: inherit;
  font-size: 14px;
  line-height: 1.55;
  color: inherit;
  max-height: 6.2em;
  background: none;
  border: none;
  outline: none;
}
.count {
  font-size: 11px;
  color: var(--muted);
  align-self: flex-end;
  line-height: 34px;
  white-space: nowrap;
}
.ask button {
  width: 34px;
  height: 34px;
  display: grid;
  place-items: center;
  background: var(--ink);
  color: white;
  border-radius: 50%;
}
.ask button:disabled {
  opacity: 1;
  background: #e9e6e3;
  color: #7b7775;
}
@media (hover: hover) and (pointer: fine) {
  .ask button:hover:not(:disabled) {
    background: #484650;
    color: white;
  }
}
@media (pointer: coarse) {
  textarea {
    font-size: 16px;
  }
}
</style>
