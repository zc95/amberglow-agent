<script setup lang="ts">
import { Sunrise, Sunset, Compass, Clock3 } from 'lucide-vue-next'
import type { Forecast, Model } from '../../api'
import { time } from '../../utils/time'
import PhotoLight from './PhotoLight.vue'

// 场次决定日出日落与方位，预报模式只影响下方天气读数。
defineProps<{ event: Forecast; source: Model }>()
</script>

<template>
  <div class="shooting-window">
    <div class="facts">
      <div>
        <span
          ><component :is="event.period === 'morning' ? Sunrise : Sunset" :size="17" />{{
            event.period === 'morning' ? '日出' : '日落'
          }}时间</span
        ><strong>{{ time(event.solar) }}</strong>
      </div>
      <div>
        <span><Clock3 :size="15" />参考拍摄时段</span
        ><strong>{{ time(event.start) }} – {{ time(event.end) }}</strong>
      </div>
      <div>
        <span><Compass :size="15" />太阳方位</span
        ><strong
          >{{ event.bearing }}° <em>{{ event.direction }}</em></strong
        >
      </div>
    </div>
    <PhotoLight v-if="event.light" :event="event" :source="source" />
  </div>
</template>
