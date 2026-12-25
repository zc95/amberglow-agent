<script setup lang="ts">
import type { Forecast } from '../../api'
import { computed } from 'vue'
import { formatVividness } from '../../utils/formatVividness'
import { visibilityMetric } from '../../utils/forecast/shootingAdvice'
import { time } from '../../utils/time'
import BaseModal from '../base/BaseModal.vue'

const props = defineProps<{ event: Forecast }>()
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
      <p>
        用 {{ event.forecast_model }} 预报的日出或日落附近三个整点的云量，估算霞光的显色潜力。取值 0 到
        1，越高越有利，不代表出现概率。低云少时遮挡可能较少，但如果中高云也很少，就难形成大片彩霞。
      </p>
      <details>
        <summary>查看计算和分档</summary>
        <p>
          GFS {{ formatVividness(event.outlooks.GFS.vividness_index) }} · ECMWF
          {{ formatVividness(event.outlooks.ECMWF.vividness_index) }}
        </p>
        <p>
          中、高云覆盖率取较大值，乘以低云未覆盖率。每套模式独立计算，三个时次按 1∶2∶1
          加权，保留三位小数。
        </p>
        <p>
          低于 0.010 表示显色潜力很低。达到
          0.010、0.050、0.200、0.400、0.600、0.800，依次为微烧、小烧、小到中烧、中烧、中到大烧、大烧。分档为本站经验值。
        </p>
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
summary {
  font-size: 13px;
  color: #934023;
}
</style>
