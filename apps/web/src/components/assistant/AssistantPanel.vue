<script setup lang="ts">
import { privacy, track } from '../../api/telemetry'
import { placeLabel } from '../../utils/placeIndex'
import { computed, ref, onMounted, onBeforeUnmount, nextTick, watch } from 'vue'
import { Aperture, Trash2, ArrowUp, Square, ArrowDown } from 'lucide-vue-next'
import { z } from 'zod'
import ForecastAction from './ForecastAction.vue'
import { resolveAction, type PageAction } from './actions'
import QuestionExamples from './QuestionExamples.vue'
import BaseConfirm from '../base/BaseConfirm.vue'
import ChatTurn, { type PendingTurn } from './ChatTurn.vue'
import { useMobileKeyboard } from '../../composables/useMobileKeyboard'
import { useForecastStore } from '../../stores/forecastStore'
import { useConversationStore } from '../../stores/conversationStore'
import {
  decideForget,
  clearChat,
  streamAnswer,
  questionLimit,
  type Forecast,
  type Model,
  type QuestionExample,
} from '../../api'
import { eventKey, label, shortDay } from '../../utils/time'

const props = defineProps<{
  examples: QuestionExample[]
  event: Forecast & { forecast_model: Model }
  id: string
  fetched: string
}>()
const chats = useConversationStore()
// 按城市和场次恢复历史，切换模式时仍能看到此前问过的内容。
const turns = computed(
  () => chats.list.find((x) => eventKey(x.scene) === eventKey(props.event))?.turns ?? [],
)
// 页面可以回看同场旧回答，当前快照与模式决定后端能否接续。
const currentTurns = computed(() =>
  turns.value.filter((t) => t.snapshot === props.id && t.forecast_model === props.event.forecast_model),
)
const clearing = ref(false)
const clearAll = ref(false)
const clearError = ref('')
// 草稿、待确认的清空操作和未完成的问题只保留在组件内。
const question = ref('')
const confirmingClear = ref(false)
const pending = ref<PendingTurn>()
// 操作只保留在当前面板。切场、刷新或再提问后，旧回答没有可执行按钮。
const forgetLabels = {
  equipment: '本场设备',
  preference: '本场偏好',
  experience: '本场经验',
  summary: '本场摘要',
  'profile.equipment': '常用设备',
  'profile.preference': '长期偏好',
  'profile.experience': '经验',
  'profile.habit': '拍摄习惯',
  'profile.response_style': '回答风格',
}
const forgetSchema = z.object({
  revision: z.uuid(),
  fields: z.array(z.enum(Object.keys(forgetLabels) as (keyof typeof forgetLabels)[])).min(1),
})
const forget = ref<z.infer<typeof forgetSchema>>()
const sky = useForecastStore()
const canAsk = computed(() => !!props.id && !sky.snapshotExpired)
async function decide(confirm: boolean) {
  if (!forget.value || clearing.value) return
  clearing.value = true
  clearError.value = ''
  try {
    await decideForget(props.event, props.id, forget.value.revision, confirm)
    sky.toast(confirm ? '已删除所选记忆' : '已取消，记忆保留')
  } catch (e) {
    clearError.value = (e as Error).message
  } finally {
    forget.value = undefined
    clearing.value = false
  }
}
const suggestion = ref<{ at: number; action: PageAction }>()
const progress = computed(() => !!pending.value && !pending.value.error)
// 把进行中的提问临时拼到列表尾部，只有完整回答才进入持久化历史。
const messages = computed(() => (pending.value ? [...turns.value, pending.value] : turns.value))
// 滚动区、输入框和整个表单分别用于定位消息、恢复焦点和测量遮挡。
const thread = ref<HTMLElement>()
const editor = ref<HTMLTextAreaElement>()
const composer = ref<HTMLElement>()
const { keyboardOpen, extraSpace, focus, blur } = useMobileKeyboard(composer)
const away = ref(false)
let controller: AbortController | undefined

/** 停止当前回答并恢复原问题，便于继续编辑。 */
function cancel() {
  controller?.abort()
  controller = undefined
  question.value = pending.value?.question ?? ''
  pending.value = undefined
  void nextTick(() => editor.value?.focus({ preventScroll: true }))
}
watch(
  () => sky.snapshotExpired,
  (expired) => {
    if (!expired) return
    if (progress.value) cancel()
    suggestion.value = undefined
  },
)
onBeforeUnmount(() => controller?.abort())
/** 离底部超过 48 像素时标记为正在阅读上文。 */
function trackPosition() {
  const el = thread.value
  away.value = !!el && el.scrollHeight - el.scrollTop - el.clientHeight > 48
}
/**
 * 展开回答步骤时让新增内容进入可视区。
 * @param event 来自详情折叠元素的开合事件
 */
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
/** 让最新一轮的开头可见，长回答从头读起。 */
function revealLatest() {
  const el = thread.value
  if (!el) return
  const last = el.lastElementChild as HTMLElement | null
  el.scrollTop = last?.offsetTop ?? el.scrollHeight
  trackPosition()
}
/** 直接跳到对话末尾，方便查看最后一段。 */
function toBottom() {
  if (thread.value) thread.value.scrollTop = thread.value.scrollHeight
}
onMounted(revealLatest)
watch(
  question,
  () => {
    const el = editor.value
    if (!el) return
    // 先解除旧高度，删除文字时输入框才能随内容一起收缩。
    el.style.height = 'auto'
    el.style.height = el.scrollHeight + 'px'
  },
  { flush: 'post' },
)

/**
 * 区分发送、换行与输入法选词。
 * @param e 输入框收到的键盘事件
 */
function onEnter(e: KeyboardEvent) {
  // 中文输入法确认候选词也可能触发回车，组合输入期间不提交，Shift+Enter 保留换行。
  if (e.shiftKey || e.isComposing || e.keyCode === 229) return
  e.preventDefault()
  void ask(question.value)
}
/**
 * 发起单轮问答，成功后才保存到本地。
 * @param raw 输入框或示例提供的原始问题
 */
async function ask(raw: string) {
  const q = raw.trim()
  // 从后台恢复时，跨日定时器可能还没有执行。
  sky.now = Date.now()
  if (!q || q.length > questionLimit || progress.value || clearing.value || !canAsk.value) return
  track('ask')
  // 每次提交使用独立的取消信号，停止后重试不会继承上一次的中止状态。
  forget.value = undefined
  clearError.value = ''
  suggestion.value = undefined
  const current = new AbortController()
  controller = current
  const typing = editor.value === document.activeElement
  if (keyboardOpen.value) editor.value?.blur()
  const at = Date.now()
  // 先渲染问题和空步骤列表，收到最终答案后再写入会话记录。
  pending.value = { question: q, at, trace: [], partial: '', error: '', result: null }
  question.value = ''
  void nextTick(revealLatest)
  // 每轮各自缓冲。工具开始、停止、换场或收到完整 answer 时，旧片段都不能再写回。
  let buffer = ''
  let frame: number | undefined
  function discard() {
    if (frame !== undefined) cancelAnimationFrame(frame)
    frame = undefined
    buffer = ''
  }
  current.signal.addEventListener('abort', discard, { once: true })
  function flush() {
    frame = undefined
    if (controller !== current || !pending.value) return
    pending.value.partial += buffer
    buffer = ''
    void nextTick(() => {
      if (controller === current && !away.value) toBottom()
    })
  }
  try {
    // 另一个标签页可能在生成期间遗忘了偏好，旧回答不能再写回本地。
    const revision = chats.revision
    const {
      action,
      forget: proposal,
      ...result
    } = await streamAnswer(
      props.event,
      props.id,
      q,
      current.signal,
      // 处理步骤和回答正文单独保存，方便折叠查看过程。
      (s) => {
        // 请求取消后仍可能收到缓冲区中的事件，用请求对象区分新旧问答。
        if (controller !== current || !pending.value) return
        // 模型可能先输出一段草稿才请求工具。新步骤意味着上一轮还没给出最终回答。
        discard()
        pending.value.partial = ''
        const trace = pending.value.trace
        const index = trace.findIndex((row) => row.pending && row.tool_call_id === s.tool_call_id)
        if (index < 0) trace.push(s)
        else trace[index] = s
      },
      // 增量文字只在当前回答中展示，切换场次或停止后丢弃迟到的片段。
      (text) => {
        if (controller !== current || !pending.value || !text) return
        buffer += text
        // 首段立即显示，后续同一帧内只解析一次 Markdown。在绘制前先让滚动事件更新阅读位置。
        if (!pending.value.partial) flush()
        else frame ??= requestAnimationFrame(flush)
      },
    )
    if (current.signal.aborted) return
    if (revision !== chats.revision) throw new Error('其他页面已更新记忆，请重新提问。')
    // 保存回答来源的快照和获取时间，方便区分旧回答与刚刷新的数据。
    forget.value = forgetSchema.safeParse(proposal).data
    const instruction = resolveAction(action, props.event)
    if (instruction) suggestion.value = { at, action: instruction }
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
      // 出错时保留失败步骤，并把原问题放回输入框，方便修改或重试。
      pending.value.error = (e as Error).message
      question.value = q
    }
  } finally {
    discard()
    current.signal.removeEventListener('abort', discard)
    if (controller === current && !current.signal.aborted) {
      controller = undefined
      // 阅读上文或展开步骤时保留用户的滚动位置。
      const follow = !away.value && !thread.value?.querySelector('article:last-child details[open]')
      await nextTick()
      if (follow) toBottom()
      else trackPosition()
      if (typing && document.activeElement === document.body && matchMedia('(pointer: fine)').matches)
        editor.value?.focus({ preventScroll: true })
    }
  }
}
function confirmReset(all: boolean) {
  clearAll.value = all
  confirmingClear.value = true
}
/** 确认后清除当前场次的历史、临时回答和草稿。 */
async function reset() {
  confirmingClear.value = false
  const event = props.event
  const all = clearAll.value
  clearing.value = true
  clearError.value = ''
  try {
    await clearChat(all ? undefined : event)
    suggestion.value = undefined
    chats.remove(all ? undefined : eventKey(event))
    if (all || eventKey(event) === eventKey(props.event)) {
      pending.value = undefined
      question.value = ''
      away.value = false
    }
  } catch {
    clearError.value = '未能清空服务端记忆，本地记录已保留，请重试。'
  } finally {
    clearing.value = false
  }
}
</script>
<template>
  <section
    class="panel assistant"
    :class="{ 'keyboard-open': keyboardOpen }"
    :style="extraSpace ? { marginBottom: extraSpace + 'px' } : undefined"
  >
    <div class="between">
      <h2 class="panel-title"><Aperture aria-hidden="true" />拍摄助手</h2>
      <button
        v-if="messages.length && !progress && !clearing"
        class="clear"
        aria-label="清空对话"
        title="清空对话"
        aria-haspopup="dialog"
        @click="confirmReset(false)"
      >
        <Trash2 :size="16" aria-hidden="true" />
      </button>
    </div>
    <BaseConfirm
      v-if="forget"
      title="确认遗忘这些记忆？"
      action="确认遗忘"
      @cancel="decide(false)"
      @confirm="decide(true)"
    >
      {{
        forget.fields.map((key) => forgetLabels[key]).join('、')
      }}。确认后同时清除本场的服务端问答和摘要。<span
        v-if="forget.fields.some((key) => key.startsWith('profile.'))"
        >长期偏好变动还会清除其他场次的服务端问答、摘要和同名条件。</span
      >本机仍可回看原对话。
    </BaseConfirm>
    <BaseConfirm
      v-if="confirmingClear"
      :title="clearAll ? '清空所有聊天记忆？' : '清空本场对话？'"
      action="确认清空"
      @cancel="confirmingClear = false"
      @confirm="reset"
    >
      <span v-if="clearAll">删除本浏览器的全部对话、服务端短期记忆和长期偏好。</span>
      <span v-else>删除本场对话与拍摄条件，保留长期偏好和其他场次的对话。</span>
    </BaseConfirm>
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
        >
          <ForecastAction
            v-if="suggestion && suggestion.at === turn.at"
            :key="suggestion.action.id"
            :action="suggestion.action"
          />
        </ChatTurn>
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
    <QuestionExamples
      v-else-if="canAsk"
      :examples="examples"
      :disabled="!!question.trim()"
      @ask="
        (q) => {
          track('example')
          void ask(q)
        }
      "
    />
    <small v-if="sky.snapshotExpired" role="status">{{
      sky.fallbackExpired ? '预报已过期，请刷新后再提问。' : '预报已跨日，请刷新后再提问。'
    }}</small>
    <!-- 输入区的留白也可以点击聚焦，发送和停止按钮仍各自处理点击。 -->
    <form ref="composer" class="ask" @click.self="editor?.focus()" @submit.prevent="ask(question)">
      <textarea
        ref="editor"
        aria-label="询问拍摄助手"
        v-model="question"
        rows="1"
        :maxlength="questionLimit"
        enterkeyhint="send"
        :disabled="!canAsk || progress"
        @focus="
          () => {
            track('assistant')
            focus()
          }
        "
        @blur="blur"
        @keydown.enter="onEnter"
        :placeholder="
          !canAsk
            ? '气象数据暂不可用'
            : messages.length
              ? '继续追问…'
              : '关于天气、器材、拍摄和后期，都可以问我…'
        "
      />
      <small class="count" v-if="question.length >= questionLimit - 20" aria-live="polite"
        >{{ question.length }}/{{ questionLimit }}</small
      >
      <button
        v-if="progress"
        type="button"
        aria-label="停止分析"
        @click="
          () => {
            track('stop')
            cancel()
          }
        "
      >
        <Square :size="13" fill="currentColor" />
      </button>
      <button
        v-else
        type="submit"
        @mousedown="keyboardOpen && $event.preventDefault()"
        aria-label="发送问题"
        :disabled="!question.trim() || question.length > questionLimit || !canAsk"
      >
        <ArrowUp :size="19" />
      </button>
    </form>
    <small v-if="clearError" role="alert" class="ai-note save-warning">{{ clearError }}</small>
    <small v-if="chats.temporary" role="alert" class="ai-note save-warning">
      本地记录未完全保存，刷新后可能丢失。
      <button type="button" @click="chats.persist()">重试保存</button>
    </small>
    <small v-else-if="chats.saveConflict" role="alert" class="ai-note save-warning">
      其他页面已更新记录，本页未保存的变更已失效，请检查本地记录。
    </small>
    <small v-else class="ai-note"
      >AI 回答仅供参考。本机保留最近 30 场对话，每场最多 50 轮。启用服务端记忆时，近期问答保留 48
      小时，偏好闲置 30 天后过期。
      <template v-if="privacy?.archive"
        >为排查问题，另存部分脱敏的问答 30
        天，清空时同步删除对应归档。备份按独立周期过期，请勿输入敏感信息。</template
      >
      <template v-else-if="!privacy">暂时无法确认问答归档设置，请勿输入敏感信息。</template>
      <button class="forget" type="button" :disabled="progress || clearing" @click="confirmReset(true)">
        清空所有聊天记忆
      </button>
    </small>
  </section>
</template>
<style scoped>
.forget {
  background: none;
  color: inherit;
  text-decoration: underline;
  border: 0;
  padding: 0;
  cursor: pointer;
  font: inherit;
}
.assistant {
  --muted: #686972;
}
.muted {
  margin: 4px 0 18px;
  font-size: 13px;
}
.clear {
  display: grid;
  place-items: center;
  width: 38px;
  height: 38px;
  margin: -5px -10px -5px 0;
  color: var(--muted);
  border-radius: var(--radius-control);
}
@media (hover: hover) and (pointer: fine) {
  .clear:hover {
    color: #a43c36;
    background: #fbf1f0;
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
  font-size: 15px;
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
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 8px;
  padding: 13px 10px 10px 15px;
  border: 1px solid #dadadd;
  border-radius: var(--radius-inset);
  cursor: text;
  -webkit-tap-highlight-color: transparent;
  box-shadow: 0 2px 5px #25253008;
  transition:
    border-color 150ms ease,
    box-shadow 150ms ease;
}
.ask:focus-within {
  border-color: #92939b;
  box-shadow: 0 0 0 3px #2828300a;
}
/* 输入框占满上行，长问题自动增高，最多展示四行。 */
textarea {
  grid-column: 1/-1;
  min-width: 0;
  padding: 0 5px 0 0;
  resize: none;
  font: inherit;
  font-size: 15px;
  line-height: 1.6;
  color: inherit;
  max-height: 6.4em;
  background: none;
  border: none;
  outline: none;
}
textarea::placeholder {
  color: #74757d;
}
.count {
  align-self: center;
  justify-self: end;
  font-size: 12px;
}
.ask button {
  grid-column: 2;
  width: 36px;
  height: 36px;
  display: grid;
  place-items: center;
  background: var(--ink);
  color: white;
  border-radius: 50%;
}
.ask button:disabled {
  opacity: 1;
  background: #ededee;
  color: #76777e;
}
.ai-note {
  color: #73747c;
  font-size: 12px;
  line-height: 1.65;
}
.save-warning {
  color: #915339;
}
.save-warning button {
  color: inherit;
  text-decoration: underline;
  text-underline-offset: 3px;
}
@media (hover: hover) and (pointer: fine) {
  .ask button:hover:not(:disabled) {
    background: #484850;
    color: white;
  }
}
@media (pointer: coarse) {
  textarea {
    font-size: 16px;
  }
  .ask button {
    width: 40px;
    height: 40px;
  }
}
</style>
