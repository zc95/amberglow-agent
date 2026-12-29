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
  citationCount?: number
}>()
// 结束时的耗时可能为 0。只有未收到结束值且没有失败时才显示进行中。
const active = computed(() => props.elapsed == null && !props.failed)
// 回答结束后使用保存的耗时，回看历史时不再按当前时间累加。
const status = computed(() => {
  if (props.failed) return '处理已中断'
  if (props.elapsed == null) {
    const last = props.rows.at(-1)
    if (last?.pending) return '正在' + last.step
    return last?.retrieval ? '整理回答中' : '思考中'
  }
  return props.elapsed < 1000 ? '用时不到 1 秒' : `已处理 ${Math.round(props.elapsed / 1000)} 秒`
})
</script>

<template>
  <span v-if="failed && !rows.length" class="activity">{{ status }}</span>
  <details v-else class="activity">
    <summary>
      <span>{{ status }}</span><ChevronRight class="fold" :size="14" />
    </summary>
    <ol>
      <li v-if="active && !rows.length" class="current">正在处理问题</li>
      <li
        v-for="(row, i) in rows"
        :key="i"
        :class="{ current: active && row.pending, warn: row.warning }"
      >
        <CircleAlert v-if="row.warning" :size="12" />
        {{ row.step
        }}<span v-if="row.detail && (!row.retrieval || row.warning)" class="detail">{{
          row.detail
        }}</span>
        <span v-if="row.retrieval" class="duration">{{ row.ms }} ms</span>
        <div v-if="row.retrieval" class="retrieval">
          <div>
            向量召回 {{ row.retrieval.vector }} 段 · BM25 关键词召回 {{ row.retrieval.keyword }} 段
          </div>
          <div>
            RRF 融合去重后 {{ row.retrieval.fused }} 段<span v-if="row.retrieval.reranked">
              · 交叉编码器重排前 {{ row.retrieval.reranked }} 段</span
            >
          </div>
          <div>
            知识库 v{{ row.retrieval.release }} ·
            <span
              v-if="row.retrieval.provided != null && row.retrieval.provided < row.retrieval.selected"
              >筛选命中 {{ row.retrieval.selected }} 段，受上下文限制，最终提供
              {{ row.retrieval.provided }} 段</span
            >
            <span v-else-if="row.retrieval.selected"
              >筛选后保留 {{ row.retrieval.selected }} 段供回答参考</span
            >
            <span v-else>筛选后无可用片段</span>
          </div>
        </div>
      </li>
    </ol>
    <div class="meta" v-if="mode">
      <span v-if="citationCount">引用 {{ citationCount }} 段资料 · </span>
      <span v-else-if="rows.some((row) => row.retrieval)">本次未引用知识库资料 · </span>
      {{ mode }} · {{ rows.length }} 步 · {{ elapsed }} ms<span v-if="tokens">
        · {{ tokens.toLocaleString() }} tokens</span
      >
    </div>
  </details>
</template>

<style scoped>
.activity {
  color: var(--muted);
  font-size: 12px;
  line-height: 1.55;
}
summary {
  width: fit-content;
  display: flex;
  align-items: center;
  gap: 3px;
  min-height: 28px;
  list-style: none;
  border-radius: var(--radius-tag);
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
ol {
  list-style: none;
  margin: 5px 0 10px 5px;
  padding: 0 0 0 14px;
  border-left: 1px solid #dedde0;
}
li {
  position: relative;
  color: #565761;
  font-size: 13px;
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
.duration,
.retrieval {
  color: var(--muted);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}
.duration {
  margin-left: 7px;
  white-space: nowrap;
}
.retrieval {
  margin: 3px 0 8px;
  line-height: 1.8;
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
