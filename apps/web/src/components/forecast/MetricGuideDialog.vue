<script setup lang="ts">
import type { Forecast, VividnessBand } from '../../api'
import { formatVividness } from '../../utils/formatVividness'
import { time } from '../../utils/time'
import BaseModal from '../base/BaseModal.vue'

defineProps<{ event: Forecast; bands: VividnessBand[] }>()
const emit = defineEmits<{ close: [] }>()
</script>
<template>
  <BaseModal title="火烧云指数说明" @close="emit('close')">
    <section>
      <h3 v-if="event.vividness_index != null">
        本场预报
        <strong>{{ formatVividness(event.vividness_index, bands) }}</strong>
      </h3>
      <p v-else>本场云量资料不足，暂时无法判断。</p>
      <p v-if="event.provisional">部分辅助预报缺失，本场指数为暂估，建议稍后复查。</p>
      <p>火烧云指数范围为 0～100。数值越高，越有利于形成鲜艳的霞光。指数不代表火烧云的出现概率。</p>
      <details>
        <summary>了解计算方法</summary>
        <p>
          GFS {{ formatVividness(event.outlooks.GFS.vividness_index, bands) }} · ECMWF
          {{ formatVividness(event.outlooks.ECMWF.vividness_index, bands) }}
        </p>
        <p>
          两套模式分别计算。先扣除低云遮挡的部分，估算拍摄时段内能看到多少中高云。云况持续稳定比云量短时突增更有利。
        </p>
        <p>
          再看太阳方向约 60 和 150
          公里处的云层会挡住多少阳光。气溶胶、能见度、雾和降水概率中，只取影响最大的一项来修正得分。
        </p>
        <p>
          头顶少云时，远处的云带也可能显色。系统分别给本地和远景打分，取较高值换算成 0～100
          的指数。计算权重尚未用实拍数据校准。
        </p>
      </details>
      <details>
        <summary>到现场看什么？</summary>
        <p>
          先看{{ event.direction }}（{{
            event.bearing
          }}°）的地平线。留意低云下方有没有透光的亮缝，再看头顶的云底有没有开始泛暖。
        </p>
        <p v-if="event.period === 'morning'">
          {{ time(event.solar) }} 日出。建议从
          {{ time(event.start) }} 开始观察，云边一旦出现粉色或橙色就可以拍，不必等太阳露头。
        </p>
        <p v-else>
          {{ time(event.solar) }} 日落。太阳落下后，若云底还在变亮，可以继续等到
          {{ time(event.end) }} 左右。也别忘了转身看看身后的云。
        </p>
      </details>
    </section>
  </BaseModal>
</template>
<style scoped>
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
details {
  border-top: 1px solid var(--border);
  margin-top: 12px;
}
summary {
  padding-top: 12px;
  color: #934023;
}
</style>
