<script setup lang="ts">
import { computed } from 'vue'
import type { Snapshot } from '../../api'
import { time } from '../../utils/time'
import BaseModal from '../base/BaseModal.vue'

const props = defineProps<{ snapshot: Snapshot }>()
const emit = defineEmits<{ close: [] }>()
// 区分模式起报时次与本站获取时间，各来源可以独立更新。
const sources = computed(() => {
  const s = props.snapshot
  const clouds = s.cloud_at ?? s.fetched_at
  return [
    { name: 'GFS', detail: '分层云量、风速', run: s.reference_runs?.GFS, fetched: clouds },
    { name: 'ECMWF', detail: '分层云量、风速', run: s.reference_runs?.ECMWF, fetched: clouds },
    { name: 'CAMS', detail: 'AOD、PM2.5', run: s.reference_runs?.CAMS, fetched: s.frames[0]?.air_at },
    { name: '近地天气', detail: '能见度、降水概率、雾', fetched: s.surface_at },
  ]
})
</script>
<template>
  <BaseModal title="数据更新时间" @close="emit('close')">
    <p class="sub">均为北京时间。顶部显示本地预报最近一次更新的时间。</p>
    <table class="sources">
      <thead>
        <tr>
          <th>数据来源</th>
          <th>参考起报</th>
          <th>本站获取</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="source in sources" :key="source.name">
          <th scope="row">
            {{ source.name }}<small>{{ source.detail }}</small>
          </th>
          <td v-if="source.run">
            {{ time(source.run) }}<small>{{ source.run.slice(5, 10).replace('-', '/') }}</small>
          </td>
          <td v-else class="sub">{{ source.name === '近地天气' ? '组合预报' : '暂无批次' }}</td>
          <td>{{ source.fetched ? time(source.fetched) : '—' }}</td>
        </tr>
      </tbody>
    </table>
    <p class="sub">
      起报时间是预报计算的起点。云量和空气质量按批次更新，近地天气单独更新。刷新时会复用有效数据，区域图按需获取。
    </p>
  </BaseModal>
</template>
<style scoped>
.sources {
  width: 100%;
  margin: 14px 0;
  border-collapse: collapse;
  font-size: 14px;
  font-variant-numeric: tabular-nums;
}
.sources :is(th, td) {
  text-align: right;
  padding: 11px 0;
  border-bottom: 1px solid var(--border);
}
.sources th:first-child {
  text-align: left;
  width: 46%;
}
.sources thead th,
.sources small,
.sub {
  color: var(--muted);
  font-size: 12px;
  font-weight: 400;
}
.sources small {
  display: block;
  margin-top: 3px;
}
p.sub {
  line-height: 1.7;
  font-size: 13px;
}
</style>
