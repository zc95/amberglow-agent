<script setup lang="ts">
import { useForecastStore } from '../../stores/forecastStore'
import BaseModalTransition from '../base/BaseModalTransition.vue'
import EvaluationDialog from './EvaluationDialog.vue'

// 状态组件独立于成功结果挂载，首次请求还没有快照时也能显示错误和重试入口。
const sky = useForecastStore()
</script>

<template>
  <div v-if="sky.error" role="alert" class="warning">
    {{ sky.error }} <button @click="sky.load()">重新加载</button>
  </div>
  <BaseModalTransition>
    <EvaluationDialog v-if="sky.showProgress" />
  </BaseModalTransition>
</template>
