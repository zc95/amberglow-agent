<script setup lang="ts">
import { scales, type Kind } from '../../utils/map/fieldScale'
// 图例直接使用着色函数的色阶表，缩略版只改变展示尺寸。
defineProps<{ kind: Kind; mini?: boolean }>()
</script>
<template>
  <div class="legend" :class="{ mini }">
    <div class="ramp" aria-hidden="true">
      <i v-for="color in scales[kind].colors" :key="color" :style="{ background: color }"></i>
    </div>
    <div class="ticks">
      <span>0</span>
      <span v-if="!mini">{{ kind === 'aod' ? '0.5' : '50' }}</span>
      <span>{{ kind === 'aod' ? '1.0+' : kind === 'cloud' ? '100%' : '100' }}</span>
    </div>
  </div>
</template>
<style scoped>
.legend {
  margin-top: 9px;
}
.ramp {
  display: flex;
  height: 8px;
  border-radius: 3px;
  overflow: hidden;
  outline: 1px solid #3446631c;
  outline-offset: -1px;
}
.ramp i {
  flex: 1;
}
.ticks {
  display: grid;
  grid-template-columns: 1fr 1fr 1fr;
  font-size: 11px;
  color: #646979;
  margin-top: 3px;
  text-align: center;
}
.ticks span:first-child {
  text-align: left;
}
.ticks span:last-child {
  text-align: right;
}
.mini {
  display: flex;
  align-items: center;
  gap: 5px;
  margin: 0;
}
.mini .ticks {
  display: contents;
}
.mini .ticks span:first-child {
  order: -1;
}
.mini .ramp {
  width: clamp(52px, 14vw, 88px);
  height: 6px;
}
</style>
