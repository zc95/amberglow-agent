<script setup lang="ts">
import { ref } from 'vue'
import { ArrowUpRight, ChevronRight } from 'lucide-vue-next'
import type { Citation } from '../../api'

defineProps<{ items: Citation[] }>()
const entries = ref<HTMLDetailsElement[]>([])

// 只定位当前回答内的引用，同一页面的不同回答可以各自从 1 开始编号。
function open(number: number) {
  const row = entries.value.find((el) => el.dataset.number === String(number))
  if (!row) return
  row.open = true
  row.querySelector('summary')?.focus({ preventScroll: true })
  row.scrollIntoView({ block: 'nearest' })
}
defineExpose({ open })

function publicLinks(urls: string[]) {
  return urls.filter((url) => url.startsWith('https://') && URL.canParse(url)).map((url) => new URL(url))
}
</script>

<template>
  <section class="references" aria-label="引用资料">
    <div class="label">引用资料</div>
    <details v-for="item in items" :key="item.number" ref="entries" :data-number="item.number">
      <summary>
        <span class="number">{{ item.number }}</span>
        <span
          >{{ item.title.split(' / ').at(-1) }}
          <span v-if="item.page_start" class="page">
            · PDF 第 {{ item.page_start
            }}<template v-if="item.page_end !== item.page_start">–{{ item.page_end }}</template> 页
          </span>
        </span>
        <ChevronRight :size="15" />
      </summary>
      <div class="excerpt">
        <div class="source-path">
          {{ item.title.split(' / ').slice(0, -1).join(' / ') }}
          <template v-if="item.section_line"> · 第 {{ item.section_line }} 行</template>
        </div>
        <p>{{ item.excerpt }}</p>
        <a
          v-for="link in publicLinks(item.urls)"
          :key="link.href"
          :href="link.href"
          target="_blank"
          rel="noopener noreferrer"
        >
          {{ link.hostname }} <ArrowUpRight :size="13" />
        </a>
      </div>
    </details>
  </section>
</template>

<style scoped>
.references {
  border-top: 1px solid var(--border);
  margin-top: 14px;
  padding-top: 10px;
  font-size: 13px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.label,
.page,
.source-path {
  font-size: 12px;
  color: var(--muted);
}
summary {
  display: grid;
  grid-template-columns: 18px 1fr 15px;
  align-items: baseline;
  gap: 7px;
  padding: 7px 0;
  cursor: pointer;
  list-style: none;
}
summary::-webkit-details-marker {
  display: none;
}
summary svg {
  align-self: center;
  color: var(--muted);
}
details[open] summary svg {
  transform: rotate(90deg);
}
.number {
  text-align: center;
  background: #f8eee8;
  font-size: 12px;
  border-radius: var(--radius-tag);
}
.number,
a,
summary:hover {
  color: var(--accent-ink);
}
.excerpt {
  margin: 2px 0 8px 8px;
  padding-left: 15px;
  border-left: 2px solid var(--border);
}
p {
  margin: 6px 0;
  white-space: pre-line;
}
a {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  margin-right: 10px;
  min-height: 28px;
}
</style>
