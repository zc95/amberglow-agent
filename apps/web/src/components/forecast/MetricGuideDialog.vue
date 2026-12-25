<script setup lang="ts">
import type { Forecast, VividnessBand } from '../../api'
import { computed } from 'vue'
import { formatVividness } from '../../utils/formatVividness'
import { visibilityMetric } from '../../utils/forecast/shootingAdvice'
import { time } from '../../utils/time'
import BaseModal from '../base/BaseModal.vue'

const props = defineProps<{ event: Forecast; bands: VividnessBand[] }>()
// 说明弹窗和卡片复用同一套单位换算，避免米与千米切换时显示不一致。
const sight = computed(() => visibilityMetric(props.event.surface?.visibility_m))
const emit = defineEmits<{ close: [] }>()
</script>
<template>
  <BaseModal title="指标说明" @close="emit('close')">
    <section>
      <h3>
        火烧云鲜艳度 <strong>{{ formatVividness(event.vividness_index) }}</strong>
      </h3>
      <p>综合云层、太阳方向的遮挡和空气通透度，估算霞光的显色潜力。分数越高，条件越有利。</p>
      <p v-if="event.vividness_index != null">本场为「{{ event.vividness }}」。指数不代表出现概率。</p>
      <p v-else>本场云量资料不足，暂时无法判断。</p>
      <details>
        <summary>查看计算和分档</summary>
        <p>
          GFS {{ formatVividness(event.outlooks.GFS.vividness_index) }} · ECMWF
          {{ formatVividness(event.outlooks.ECMWF.vividness_index) }}
        </p>
        <p>
          两套模式分别看日出日落前后三个整点的中高云和低云，中心整点权重加倍。 沿太阳方向约 60 和 150
          公里处的中低云越多，估计遮挡越强。
        </p>
        <p>
          AOD、能见度、雾和降水概率共同限制得分。云况持续有利、光路通畅且空气通透时才有较高加分。
          辅助资料不全时仅作基础估计。
        </p>
        <p>
          霞图结合 7 × 7
          个格点和周边地点预报插值，未采样位置仅供参考。公式和权重为经验设定，尚未用实拍数据校准。
        </p>
        <p>
          了解影响霞色的因素，可参阅
          <a
            href="https://www.atms.unca.edu/cgodfrey/cimms/html/metr2603/colors_sunset.htm"
            target="_blank"
            rel="noopener noreferrer"
            >NOAA 霞色科普</a
          >
          和<a href="https://doi.org/10.1175/JAMC-D-25-0206.1" target="_blank" rel="noopener noreferrer"
            >深圳晚霞观测研究</a
          >。
        </p>
        <p>分界值归入较高一档。</p>
        <ul>
          <li v-for="(band, i) in bands" :key="i">
            <span
              >{{ formatVividness(band.lower) }}～{{ formatVividness(bands[i + 1]?.lower ?? 2.5) }}</span
            >{{ band.label }}
          </li>
        </ul>
      </details>
    </section>
    <section>
      <h3>
        气溶胶 AOD <strong>{{ event.aod?.toFixed(2) ?? '—' }}</strong>
      </h3>
      <p>
        表示整层大气中的气溶胶让光线减弱了多少。数值越小，通常越通透。即使 AOD
        很低，近地有雾时，远处的山也可能看不清。
      </p>
      <details>
        <summary>查看来源和分档</summary>
        <p>
          采用 CAMS 全球预报的 550 nm 气溶胶光学厚度。干燥天气下，低于 0.10 为极通透，达到
          0.10、0.20、0.30、0.50、0.80 依次为通透、较通透、通透度一般、偏浑浊、浑浊。
        </p>
      </details>
    </section>
    <section>
      <h3>
        能见度 <strong>{{ sight.value }} {{ sight.unit }}</strong>
      </h3>
      <p>
        能见度表示近地面水平方向能看多远，适合判断远山和城市轮廓是否清晰。AOD
        反映整层大气对光线的衰减，两者可能受不同因素影响。
      </p>
      <p v-if="event.surface?.visibility_m != null">
        {{ time(event.valid_at) }} 预报 · {{ sight.hint }}。能见度高也不代表一定有霞光。
      </p>
      <p v-else>本场暂无能见度预报。</p>
    </section>
  </BaseModal>
</template>
<style scoped>
section + section {
  margin-top: 16px;
  padding-top: 16px;
  border-top: 1px solid var(--border);
}
h3 {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  font-size: 15px;
  margin: 0;
}
strong {
  text-align: right;
  color: #9c4023;
  font-weight: 600;
}
p,
details {
  font-size: 14px;
  line-height: 1.7;
  color: #53535e;
  margin: 6px 0 0;
}
ul {
  list-style: none;
  margin: 8px 0 0;
  padding: 0;
}
li {
  display: grid;
  grid-template-columns: 13ch 1fr;
  gap: 12px;
  margin-top: 6px;
  font-variant-numeric: tabular-nums;
}
summary {
  font-size: 13px;
  color: #934023;
}
</style>
