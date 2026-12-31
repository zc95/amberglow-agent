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
  const clouds = s.id ? (s.cloud_at ?? s.fetched_at) : null
  return [
    {
      name: 'GFS',
      stale: s.stale_sources?.includes('cloud'),
      detail: '分层云量、风速',
      run: s.reference_runs?.GFS,
      fetched: clouds,
    },
    {
      name: 'ECMWF',
      stale: s.stale_sources?.includes('cloud'),
      detail: '分层云量、风速',
      run: s.reference_runs?.ECMWF,
      fetched: clouds,
    },
    {
      name: 'CAMS',
      stale: s.stale_sources?.includes('air'),
      detail: 'AOD、PM2.5',
      run: s.reference_runs?.CAMS,
      fetched: s.frames[0]?.air_at,
      oldest: s.stale_at?.air,
    },
    {
      name: '近地天气',
      stale: s.stale_sources?.includes('surface'),
      detail: '能见度、降水概率、雾',
      fetched: s.surface_at,
      oldest: s.stale_at?.surface,
    },
  ]
})
</script>
<template>
  <BaseModal title="数据更新时间" @close="emit('close')">
    <p class="latest">
      本地预报更新于 <strong>{{ time(snapshot.fetched_at) }}</strong>（北京时间）
    </p>
    <table class="sources">
      <thead>
        <tr>
          <th scope="col">数据来源</th>
          <th scope="col">参考起报</th>
          <th scope="col">本站获取</th>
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
          <td>
            {{ source.fetched ? time(source.fetched) : '缺测'
            }}<small
              v-if="
                source.oldest && source.fetched && Date.parse(source.oldest) < Date.parse(source.fetched)
              "
            >
              部分沿用，最早 {{ time(source.oldest) }} </small
            ><small v-else-if="source.stale">沿用旧值</small>
          </td>
        </tr>
      </tbody>
    </table>
    <p class="sub">
      起报时间指预报计算的起点。云量和空气质量按批次更新，近地天气独立更新。刷新会复用有效数据，区域图按需获取。
    </p>
  </BaseModal>
</template>
<style scoped>
.latest strong {
  margin-left: 2px;
  font-size: 17px;
}
.sources {
  width: 100%;
  margin: 14px 0;
  border-collapse: collapse;
  font-size: 14px;
  line-height: 1.45;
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
  color: var(--modal-muted);
  font-size: 12px;
  font-weight: 400;
}
.sources small {
  display: block;
  margin-top: 3px;
}
.sources td:last-child {
  color: var(--ink);
  font-weight: 550;
}
.sources thead th {
  padding-block: 4px 9px;
}
p.sub {
  text-wrap: pretty;
  line-height: 1.7;
  font-size: 13px;
}
</style>
