<script setup lang="ts">
import { Map as MapIcon } from 'lucide-vue-next'
import { computed } from 'vue'
import type { Forecast, Snapshot, Model } from '../../api'
import { time } from '../../utils/time'
import { overlays, layerValue } from '../../utils/map/regionGrid'
import { cloudColor } from '../../utils/map/fieldScale'
import { lowCloudGap, lowCloudLimit } from '../../utils/forecast/shootingAdvice'
import ForecastAtlas from '../map/ForecastAtlas.vue'
import MapScale from '../map/MapScale.vue'
const props = defineProps<{ event: Forecast; snapshot: Snapshot; active: number; source: Model }>()
// 表格只展示当前模式，分歧提示仍需读取同一整点的两套低云预报。
const lowGap = computed(() => lowCloudGap(props.event))
const rows = ['high', 'mid', 'low'] as const
// 缺测与无云含义不同，保留有效的 0%。
const pct = (value: number | null) => (value == null ? '—' : Math.round(value) + '%')
</script>
<template>
  <section class="panel weather">
    <h2 class="panel-title"><MapIcon aria-hidden="true" />火烧云地图</h2>
    <ForecastAtlas v-if="snapshot.id" :snapshot="snapshot" :active="active" :source="source" />
    <p class="sub" v-else>区域预报暂不可用</p>
    <div class="between section-title">
      <h3>逐时分层云量 · {{ source }}</h3>
      <MapScale kind="cloud" mini />
    </div>
    <table v-if="event.trend.length" class="heat" :aria-label="source + ' 逐时分层云量'">
      <thead>
        <tr>
          <th scope="col">云层</th>
          <th
            v-for="hour in event.trend"
            :key="hour.time"
            scope="col"
            :class="{ current: hour.time === event.valid_at }"
            :aria-label="hour.time === event.valid_at ? time(hour.time) + '，本场参考时次' : undefined"
          >
            {{ time(hour.time) }}
          </th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="k in rows" :key="k">
          <th scope="row">{{ overlays[k] }}</th>
          <td
            v-for="hour in event.trend"
            :key="hour.time"
            :class="{ current: hour.time === event.valid_at }"
            :style="cloudColor(layerValue(hour.models, source, k))"
          >
            {{ pct(layerValue(hour.models, source, k)) }}
          </td>
        </tr>
      </tbody>
    </table>
    <p v-else class="sub">暂无逐时资料</p>

    <p v-if="lowGap != null && lowGap > lowCloudLimit" class="uncertain">
      {{ time(event.valid_at) }} 低云量预报差异较大，GFS {{ pct(event.models.GFS.low) }}、ECMWF
      {{ pct(event.models.ECMWF.low) }}。
    </p>
  </section>
</template>
<style scoped>
.legend {
  justify-content: flex-end;
}
h3 {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
}
.section-title {
  border-top: 1px solid var(--border);
  margin-top: 18px;
  padding-top: 16px;
}
.heat {
  border-collapse: separate;
  border-spacing: 4px;
  table-layout: fixed;
  margin: 8px 0 0;
}
.heat td,
.heat th {
  padding: 7px 0;
  text-align: center;
  border: none;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  border-radius: var(--radius-tag);
}
.heat th {
  font-weight: 550;
  color: #535766;
}
.heat th:first-child {
  width: 40px;
  text-align: left;
}
.heat td {
  font-weight: 500;
  box-shadow: inset 0 0 0 1px #48557412;
  background: #f5f4f3;
}
/* 只强调参考时次的列头，数据区的蓝色始终与云量图例一致。 */
.heat th.current {
  color: var(--accent-ink);
  background: var(--accent-tint);
  font-weight: 650;
}
.heat td.current {
  font-weight: 650;
  box-shadow: inset 0 0 0 1px #26385759;
}
.uncertain {
  font-size: 13px;
  line-height: 1.6;
  margin-top: 10px;
  color: #8a4936;
}
@media (max-width: 1020px) {
  h3 {
    font-size: 13px;
  }
  .heat {
    border-spacing: 3px;
  }
  .heat th,
  .heat td {
    font-size: 12px;
  }
  .heat th:first-child {
    width: 30px;
  }
}
</style>
