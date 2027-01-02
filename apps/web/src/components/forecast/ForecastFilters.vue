<script setup lang="ts">
import { track } from '../../api/telemetry'
import { ref, watch } from 'vue'
import { RefreshCw, Info, MapPin, ChevronDown } from 'lucide-vue-next'
import { forecastModels } from '../../api'
import BaseModalTransition from '../base/BaseModalTransition.vue'
import BaseSlidingGroup from '../base/BaseSlidingGroup.vue'
import { useForecastStore } from '../../stores/forecastStore'
import { localName, placeLabel } from '../../utils/placeIndex'
import { time } from '../../utils/time'
import LocationDialog from '../location/LocationDialog.vue'
import DataUpdatesDialog from './DataUpdatesDialog.vue'
import ModelGuideDialog from './ModelGuideDialog.vue'
import SceneStrip from './SceneStrip.vue'

const sky = useForecastStore()
// 筛选栏只允许一个弹窗打开。外部切换城市后，旧快照的说明随之关闭。
const modal = ref<'city' | 'sources' | 'models' | ''>('')
watch(
  () => sky.city,
  () => (modal.value = ''),
)
/**
 * 关闭选择器并按需加载预报。
 * @param city 被选地点的业务查询键
 */
function pick(city: string) {
  if (city !== sky.city) track('city')
  modal.value = ''
  // 重复选择当前城市通常无需重查，但加载中可切回原城市，失败时也允许重试。
  if (city !== sky.city || sky.busy || sky.error) sky.load(city)
}
</script>

<template>
  <BaseModalTransition>
    <LocationDialog v-if="modal === 'city'" :current="sky.city" @close="modal = ''" @select="pick" />
  </BaseModalTransition>
  <header class="filters" aria-label="预报筛选">
    <button
      class="location row"
      @click="modal = 'city'"
      :aria-expanded="modal === 'city'"
      aria-haspopup="dialog"
      :title="placeLabel(sky.city)"
      aria-label="选择城市"
    >
      <MapPin :size="18" />
      <span class="full-location">{{ placeLabel(sky.city) }}</span>
      <span class="short-location">{{ localName(sky.city) }}</span>
      <ChevronDown :size="15" />
    </button>
    <template v-if="sky.selected && sky.data">
      <SceneStrip
        v-if="!sky.fallbackExpired"
        :today="sky.today"
        :events="sky.events"
        :bands="sky.data.snapshot.vividness_bands"
        :available="sky.available"
        :active="sky.active"
        @select="
          (index) => {
            if (sky.active !== index)
              track(sky.events[index]?.period === 'morning' ? 'sunrise' : 'sunset')
            sky.active = index
          }
        "
      />
      <div class="forecast-tools">
        <BaseSlidingGroup class="switch" aria-label="预报模式">
          <button
            v-for="model in forecastModels"
            :key="model"
            :aria-pressed="sky.source === model"
            @click="
              () => {
                if (sky.source !== model) track(model)
                sky.source = model
              }
            "
          >
            {{ model }}
          </button>
        </BaseSlidingGroup>
        <button
          class="model-guide"
          aria-haspopup="dialog"
          aria-label="预报模式怎么选"
          @click="modal = 'models'"
        >
          怎么选
        </button>
        <div class="updated">
          <button
            v-if="sky.data.status !== 'unavailable'"
            class="row"
            aria-label="数据更新时间"
            @click="modal = 'sources'"
          >
            <span
              ><span class="update-label"><span class="update-prefix">数据</span>更新于 </span
              >{{ time(sky.data.snapshot.fetched_at) }}</span
            >
            <Info :size="14" />
          </button>
          <button
            class="row refresh"
            :disabled="sky.busy"
            @click="sky.load(sky.city, true)"
            aria-label="刷新预报"
            title="刷新当前城市全部场次和模式的预报"
          >
            <RefreshCw :size="15" :class="{ spin: sky.showProgress }" />
            <span v-if="sky.data.status === 'unavailable'">重新获取</span>
          </button>
        </div>
      </div>
    </template>
  </header>

  <BaseModalTransition>
    <ModelGuideDialog v-if="modal === 'models'" @close="modal = ''" />
  </BaseModalTransition>
  <BaseModalTransition>
    <DataUpdatesDialog
      v-if="modal === 'sources' && sky.data"
      :snapshot="sky.data.snapshot"
      @close="modal = ''"
    />
  </BaseModalTransition>
</template>
