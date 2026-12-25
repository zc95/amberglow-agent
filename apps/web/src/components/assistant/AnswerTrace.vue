<script setup lang="ts">
import { computed } from 'vue'
import { ChevronRight, CircleAlert } from 'lucide-vue-next'
import type { TraceStep } from '../../api'
const props = defineProps<{
  rows: TraceStep[]
  elapsed?: number
  mode?: string
  tokens?: number | null
  failed?: boolean
}>()
// 结束时的耗时可能为 0。只有未收到结束值且没有失败时才显示进行中。
const active = computed(() => props.elapsed == null && !props.failed)
// 回答结束后使用保存的耗时，回看历史时不再按当前时间累加。
const status = computed(() => {
  if (props.failed) return '处理已中断'
  if (props.elapsed == null) return '思考中'
  return props.elapsed < 1000 ? '用时不到 1 秒' : `已处理 ${Math.round(props.elapsed / 1000)} 秒`
})
</script>

<template>
  <details class="activity" :class="{ live: active }">
    <summary>
      <span>{{ status }}</span><ChevronRight class="fold" :size="14" />
    </summary>
    <ol>
      <li v-if="!rows.length" class="current">正在连接拍摄助手</li>
      <li
        v-for="(row, i) in rows"
        :key="i"
        :class="{ current: active && i === rows.length - 1, warn: row.warning }"
      >
        <CircleAlert v-if="row.warning" :size="12" />
        {{ row.step }}<span v-if="row.detail" class="detail">{{ row.detail }}</span>
      </li>
    </ol>
    <div class="meta" v-if="mode">
      {{ mode }} · {{ rows.length }} 步 · {{ elapsed }} ms<span v-if="tokens">
        · {{ tokens.toLocaleString() }} tokens</span
      >
    </div>
  </details>
</template>

<style scoped>
.activity {
  color: #73717a;
  font-size: 13px;
  line-height: 1.55;
}
summary {
  width: fit-content;
  display: flex;
  align-items: center;
  gap: 3px;
  min-height: 28px;
  list-style: none;
  border-radius: 5px;
}
summary::-webkit-details-marker {
  display: none;
}
@media (hover: hover) and (pointer: fine) {
  summary:hover {
    color: var(--ink);
  }
}
.activity[open] summary {
  color: var(--ink);
}
.fold {
  transition: transform 0.16s;
}
.activity[open] .fold {
  transform: rotate(90deg);
}
@media (prefers-reduced-motion: no-preference) and (forced-colors: none) {
  .live summary span {
    background: linear-gradient(100deg, #77757e 35%, #25242b 50%, #77757e 65%) 100% 0 / 260% 100%;
    background-clip: text;
    color: transparent;
    animation: shimmer 1.9s linear infinite;
  }
}
@keyframes shimmer {
  to {
    background-position: -60% 0;
  }
}
ol {
  list-style: none;
  margin: 5px 0 10px 5px;
  padding: 0 0 0 14px;
  border-left: 1px solid #dedde0;
}
li {
  position: relative;
  color: #55545e;
}
li + li {
  margin-top: 6px;
}
li::before,
li svg {
  position: absolute;
  left: -17px;
  top: 8px;
}
li:not(.warn)::before {
  content: '';
  border-radius: 50%;
  width: 5px;
  height: 5px;
  background: #bbb9bf;
  box-shadow: 0 0 0 2px white;
}
li.current::before {
  background: var(--accent);
}
li.warn {
  color: #9f4327;
}
li svg {
  left: -20.5px;
  top: 4px;
  background: white;
}
.detail {
  margin-left: 7px;
}
.detail,
.meta {
  color: var(--muted);
  font-size: 12px;
}
.meta {
  margin: 0 0 8px;
}
</style>
