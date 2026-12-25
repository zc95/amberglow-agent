<script setup lang="ts">
import Modal from './components/Modal.vue'
import ModalTransition from './components/ModalTransition.vue'
import LocationDialog from './components/LocationDialog.vue'
import { localName, placeLabel } from './places'
import { computed, ref, watch } from 'vue'
import { Sunrise, Sunset, RefreshCw, Info, Compass, Clock3, MapPin, ChevronDown } from 'lucide-vue-next'
import { formatVividness, shootingAdvice, visibilityMetric } from './advice'
import { glowBand } from './maps/region'
import { useSky } from './store'
import { time, label, shortDay, eventKey } from './time'
import { forecastModels } from './api'
import DataUpdates from './components/DataUpdates.vue'
import PhotoLight from './components/PhotoLight.vue'
import MetricGuide from './components/MetricGuide.vue'
import SceneStrip from './components/SceneStrip.vue'
import WeatherPanel from './components/WeatherPanel.vue'
import Evaluation from './components/Evaluation.vue'
import Analysis from './components/Analysis.vue'
const sky = useSky()
const e = computed(() => sky.selected)
const sight = computed(() => visibilityMetric(e.value?.surface?.visibility_m))
const index = computed(() => Math.floor(sky.active / 2))
function pick(city: string) {
  modal.value = ''
  if (city !== sky.city || sky.busy || sky.error) sky.load(city)
}
const modal = ref<'city' | 'info' | 'sources' | 'models' | ''>('')
watch(
  () => sky.city,
  () => (modal.value = ''),
)
</script>
<template>
  <ModalTransition>
    <Evaluation v-if="sky.showProgress" />
  </ModalTransition>
  <ModalTransition>
    <LocationDialog v-if="modal === 'city'" :current="sky.city" @close="modal = ''" @select="pick" />
  </ModalTransition>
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
    <template v-if="e && sky.data">
      <SceneStrip
        :events="sky.events"
        :available="sky.available"
        :active="sky.active"
        @select="sky.active = $event"
      />
      <div class="forecast-tools">
        <div class="switch" role="group" aria-label="预报模式">
          <button
            v-for="model in forecastModels"
            :key="model"
            :aria-pressed="sky.source === model"
            @click="sky.source = model"
          >
            {{ model }}
          </button>
        </div>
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
  <template v-if="e && sky.data">
    <p class="warning" v-if="sky.data.status === 'stale' || sky.data.status === 'unavailable'">
      {{
        sky.data.status === 'stale'
          ? '暂时无法更新，以下为上一次成功获取的预报。'
          : '暂时无法获取云量，只显示天文时间。请稍后刷新。'
      }}
    </p>
    <section class="hero" :class="[e.period, { subdued: glowBand(e.vividness_index) <= 0 }]">
      <!-- 换城市或日期时重建底色层，只有同城同日切换朝晚霞时才过渡。 -->
      <span :key="e.city + e.day" class="morning-tint" aria-hidden="true"></span>
      <div class="outlook">
        <div class="eyebrow">
          <time :datetime="e.day">
            <span>{{ shortDay(e.day) }}</span>
            <span>{{
              ['周日', '周一', '周二', '周三', '周四', '周五', '周六'][new Date(e.day).getUTCDay()]
            }}</span>
          </time>
        </div>
        <h1>
          {{ ['今日', '明日'][index] }}{{ label(e) }}
          <span class="badge">
            <span class="badge-prefix">拍摄建议 · </span>{{ shootingAdvice(e) }}
          </span>
        </h1>
        <p class="reason">{{ e.shooting?.summary ?? e.reason }}</p>
        <div class="metrics">
          <div>
            <span>火烧云鲜艳度</span
            ><strong :class="{ 'vivid-glow': e.vividness_index != null && e.vividness_index >= 0.4 }">{{
              formatVividness(e.vividness_index)
            }}</strong>
            <small>{{ e.vividness ?? '资料不足' }}</small>
          </div>
          <div>
            <span>气溶胶 AOD</span
            ><strong :class="{ 'clear-air': e.aod != null && e.aod < 0.3 }">{{
              e.aod?.toFixed(2) ?? '—'
            }}</strong>
            <small>{{ e.aod_label ?? '资料不足' }}</small>
          </div>
          <div>
            <span>能见度</span
            ><strong
              >{{ sight.value }}<em v-if="sight.unit">&nbsp;{{ sight.unit }}</em></strong
            >
            <small>{{ sight.hint }}</small>
          </div>
          <button class="icon" aria-label="指标说明" @click="modal = 'info'"><Info :size="16" /></button>
        </div>
      </div>
      <div class="shooting-window">
        <div class="facts">
          <div>
            <span
              ><component :is="e.period === 'morning' ? Sunrise : Sunset" :size="17" />{{
                e.period === 'morning' ? '日出' : '日落'
              }}时间</span
            ><strong>{{ time(e.solar) }}</strong>
          </div>
          <div>
            <span><Clock3 :size="15" />参考拍摄时段</span
            ><strong>{{ time(e.start) }} – {{ time(e.end) }}</strong>
          </div>
          <div>
            <span><Compass :size="15" />太阳方位</span
            ><strong
              >{{ e.bearing }}° <em>{{ e.direction }}</em></strong
            >
          </div>
        </div>
        <PhotoLight v-if="e.light" :event="e" :source="sky.source" />
      </div>
    </section>
    <div class="dashboard">
      <WeatherPanel
        :key="sky.data.snapshot.id || e.city"
        :event="e"
        :snapshot="sky.data.snapshot"
        :source="sky.source"
        :active="sky.active"
      />
      <aside id="assistant">
        <Analysis
          :examples="sky.data.examples ?? []"
          :key="eventKey(e) + sky.data.snapshot.id + sky.source"
          :event="e"
          :id="sky.data.snapshot.id"
          :fetched="sky.data.snapshot.fetched_at"
        />
      </aside>
    </div>
    <ModalTransition>
      <Modal v-if="modal === 'models'" title="预报模式怎么选？" @close="modal = ''">
        <p>
          日常看默认的 <strong>GFS（美国）</strong> 就可以。打算早起或专程出发时，再切到
          <strong>ECMWF（欧洲）</strong> 看一眼。
        </p>
        <p>
          两套预报各自计算云量和风速。如果一套看好、另一套不看好，说明这场还有变数，临出发前再看一次预报。
        </p>
        <p class="sub">
          切换后，各场指数、拍摄建议、地图和逐时云量一起更新。气溶胶和能见度有各自的数据来源，不随模式切换。
        </p>
      </Modal>
    </ModalTransition>
    <ModalTransition>
      <DataUpdates v-if="modal === 'sources'" :snapshot="sky.data.snapshot" @close="modal = ''" />
    </ModalTransition>
    <ModalTransition>
      <MetricGuide v-if="modal === 'info'" :event="e" @close="modal = ''" />
    </ModalTransition>
  </template>
</template>
