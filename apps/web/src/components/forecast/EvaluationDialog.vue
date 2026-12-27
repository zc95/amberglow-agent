<script setup lang="ts">
import { placeLabel } from '../../utils/placeIndex'
import { computed } from 'vue'
import { Check, LoaderCircle } from 'lucide-vue-next'
import BaseModal from '../base/BaseModal.vue'
import { useForecastStore } from '../../stores/forecastStore'

const sky = useForecastStore()
// 步骤与服务端的 stage 顺序对应。短请求由预报 store 延迟显示，避免弹窗闪烁。
const steps = computed(() => [
  ['确认查询位置', placeLabel(sky.loadingCity)],
  ['核对预报批次与缓存', '北京时间 · 今明两天'],
  ['读取分层云量和近地天气', 'GFS / ECMWF IFS · 能见度与降水'],
  ['计算日出日落与预报分歧', '太阳方位与低云量差异'],
  ['核对气溶胶与细颗粒物预报', 'CAMS 气溶胶与 PM2.5'],
  ['整理拍摄条件报告', '保存本次预报'],
])
</script>
<template>
  <BaseModal loading title="正在分析拍摄条件" @close="sky.cancel">
    <div
      class="meter"
      role="progressbar"
      :aria-valuenow="sky.stage - 1"
      :aria-valuemax="steps.length"
      aria-label="评估进度"
    >
      <i
        v-for="i in steps.length"
        :key="i"
        :class="{ done: i < sky.stage, current: i === sky.stage }"
      ></i>
    </div>
    <div class="stream-status">{{ sky.stage > 1 ? 'SSE · 实时进度' : '正在连接预报服务' }}</div>
    <div aria-live="polite">
      <div
        class="step"
        v-for="([name, detail], i) in steps"
        :key="name"
        :class="{ waiting: i + 1 > sky.stage }"
      >
        <span>
          <Check v-if="i + 1 < sky.stage" :size="15" />
          <LoaderCircle v-else-if="i + 1 === sky.stage" class="spin" :size="16" />
          <template v-else>{{ i + 1 }}</template>
        </span>
        <div>
          <b>{{ name }}</b><small>{{ detail }}</small>
        </div>
      </div>
    </div>
    <template #actions>
      <button class="secondary" @click="sky.cancel">取消评估</button>
    </template>
  </BaseModal>
</template>
<style scoped>
.stream-status {
  color: var(--muted);
  font-size: 12px;
  margin-top: 10px;
}
.meter {
  display: flex;
  gap: 4px;
  margin-bottom: 6px;
}
.meter i {
  height: 4px;
  border-radius: var(--radius-track);
  background: #eee;
  flex: 1;
}
.meter .done {
  background: var(--accent);
}
.meter .current {
  background: #f4b391;
}
.step {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 12px 0;
  border-bottom: 1px solid var(--border);
  font-size: 14px;
}
.step span {
  background: #fff1e8;
  color: var(--accent);
  border-radius: 50%;
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  flex: none;
}
.waiting,
.waiting span {
  color: var(--muted);
}
.waiting span {
  background: #f5f5f5;
}
small {
  display: block;
  margin-top: 3px;
  font-size: 12px;
}
</style>
