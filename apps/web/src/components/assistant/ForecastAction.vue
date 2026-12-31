<script setup lang="ts">
import { ref } from 'vue'
import { ArrowRightLeft } from 'lucide-vue-next'
import { actions, type PageAction } from './actions'
import { useForecastStore } from '../../stores/forecastStore'
import { placeLabel } from '../../utils/placeIndex'
import { label, shortDay } from '../../utils/time'

const props = defineProps<{ action: PageAction }>()
const sky = useForecastStore()
const target = props.action.target
const from = target.forecast_model === 'GFS' ? 'ECMWF' : 'GFS'
const feedback = {
  running: '正在获取预报…',
  cancelled: '已取消，保留当前选择',
  failed: '未切换，请检查场次是否过期或稍后重试。',
  done: '已切换',
}
const status = ref<'waiting' | keyof typeof feedback>('waiting')

async function confirm() {
  if (status.value !== 'waiting' || sky.busy) return
  status.value = 'running'
  const success = await actions[props.action.name](sky, target)
  status.value = success ? 'done' : 'failed'
  if (success)
    sky.toast(
      '已切换到' +
        placeLabel(target.city) +
        ' · ' +
        shortDay(target.day) +
        label(target) +
        ' · ' +
        target.forecast_model,
    )
}
</script>

<template>
  <section class="switch-request" aria-label="预报切换确认">
    <template v-if="action.glow">
      <strong><ArrowRightLeft :size="15" />{{ target.forecast_model }} 预报的火烧云指数更高</strong>
      <span
        >当前 {{ from }} {{ action.glow[from] }} · {{ target.forecast_model }}
        {{ action.glow[target.forecast_model] }}</span
      >
    </template>
    <strong v-else
      ><ArrowRightLeft :size="15" />{{ placeLabel(target.city) }} · {{ shortDay(target.day)
      }}{{ label(target) }} · {{ target.forecast_model }}</strong
    >
    <div v-if="status === 'waiting'" class="choices">
      <button @click="status = 'cancelled'">取消</button>
      <button class="accept" :disabled="sky.busy" @click="confirm">确认切换</button>
    </div>
    <span v-else role="status">{{ feedback[status] }}</span>
  </section>
</template>

<style scoped>
.switch-request {
  margin-top: 12px;
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 12px;
  font-size: 14px;
}
strong,
.choices {
  display: flex;
  gap: 8px;
  align-items: center;
}
svg {
  flex: none;
  color: var(--accent-ink);
}
.choices {
  margin-top: 12px;
  justify-content: flex-end;
}
button {
  min-height: 40px;
  padding: 0 14px;
  border-radius: var(--radius-control);
  color: var(--muted);
}
.accept {
  color: white;
  background: var(--accent-ink);
}
button:disabled {
  opacity: 0.5;
}
span {
  display: block;
  margin-top: 6px;
  color: var(--muted);
}
</style>
