<script setup lang="ts">
import { computed } from 'vue'
import { Info } from 'lucide-vue-next'
import type { Forecast, VividnessBand } from '../../api'
import { formatVividness } from '../../utils/formatVividness'
import { visibilityMetric } from '../../utils/forecast/shootingAdvice'

const props = defineProps<{ event: Forecast; bands: VividnessBand[] }>()
defineEmits<{ explain: [] }>()
// 按能见度读数选择米或千米，并生成远景拍摄提示。
const sight = computed(() => visibilityMetric(props.event.surface?.visibility_m))
</script>

<template>
  <div class="metrics">
    <div>
      <span
        >火烧云指数<button
          class="icon"
          aria-label="火烧云指数说明"
          aria-haspopup="dialog"
          @click="$emit('explain')"
        >
          <Info :size="14" /></button
      ></span>
      <strong :class="{ 'vivid-glow': event.vividness_index != null && event.vividness_index >= 0.4 }">{{
        formatVividness(event.vividness_index, bands)
      }}</strong>
      <small>{{ event.vividness_short ?? '资料不足' }}{{ event.provisional ? ' · 暂估' : '' }}</small>
    </div>
    <div>
      <span>气溶胶 AOD</span>
      <strong :class="{ 'clear-air': event.aod != null && event.aod < 0.3 }">{{
        event.aod?.toFixed(2) ?? '—'
      }}</strong>
      <small>{{ event.aod_label ?? '资料不足' }}</small>
    </div>
    <div>
      <span>能见度</span>
      <strong
        >{{ sight.value }}<em v-if="sight.unit">&nbsp;{{ sight.unit }}</em></strong
      >
      <small>{{ sight.hint }}</small>
    </div>
  </div>
</template>
