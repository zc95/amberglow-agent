<script setup lang="ts">
import { placeLabel } from '../../utils/placeIndex'
import { Check, LoaderCircle } from 'lucide-vue-next'
import BaseModal from '../base/BaseModal.vue'
import { useForecastStore } from '../../stores/forecastStore'

const sky = useForecastStore()
// 步骤与服务端的 stage 顺序对应。短请求由预报 store 延迟显示，避免弹窗闪烁。
const steps = [
  ['确认查询位置'],
  ['核对预报批次与缓存', '北京时间 · 今明两天'],
  ['读取分层云量和近地天气', 'GFS / ECMWF IFS · 能见度与降水'],
  ['计算日出日落与预报分歧', '太阳方位与低云量差异'],
  ['核对气溶胶与细颗粒物预报', 'CAMS 气溶胶与 PM2.5'],
  ['整理拍摄条件报告', '保存本次预报'],
]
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
    <div class="stream-status">
      <span>{{ placeLabel(sky.loadingCity) }}</span>
      <span>第 {{ sky.stage }} / {{ steps.length }} 步</span>
    </div>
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
          <b>{{ name }}</b><small v-if="detail">{{ detail }}</small>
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
  display: flex;
  justify-content: space-between;
  gap: 12px;
  color: var(--modal-muted);
  font-size: 13px;
  margin: 8px 0;
}
.stream-status span:last-child {
  flex: none;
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
  background: #e59470;
}
.step {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 8px 0;
  font-size: 14px;
  color: var(--ink);
}
.step b {
  font-weight: 550;
}
.step span {
  background: var(--modal-tint);
  color: var(--modal-accent);
  border-radius: 50%;
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  flex: none;
  font-size: 12px;
}
.waiting,
.waiting span {
  color: var(--modal-muted);
}
.waiting span {
  background: var(--modal-surface);
}
.waiting b {
  font-weight: 400;
}
small {
  display: block;
  font-size: 12px;
}
.secondary {
  border-color: var(--border);
  background: var(--modal-surface);
}
</style>
