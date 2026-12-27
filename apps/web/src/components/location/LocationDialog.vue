<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Search, ChevronRight, MapPin, Check } from 'lucide-vue-next'
import {
  childrenOf,
  places,
  searchPlaces,
  locationFor,
  pathTo,
  type Place,
} from '../../utils/placeIndex'
import BaseModal from '../base/BaseModal.vue'
const props = defineProps<{ current: string }>()
const emit = defineEmits<{ select: [key: string]; close: [] }>()
const query = ref('')
const selected = ref('')
const body = ref<HTMLElement>()
// 弹窗内浏览行政区只改变本地路径，确认选择后才通知页面切换预报。
const parent = computed(() => places.get(selected.value))
const crumbs = computed(() => (parent.value ? pathTo(parent.value) : []))
const results = computed(() => searchPlaces(query.value))
const defaults = [
  '320500',
  '320100',
  '310000',
  '330100',
  '110000',
  '440100',
  '440300',
  '510100',
  '500000',
  '610100',
  '350200',
  '370200',
]
  .map((code) => places.get(code))
  .filter((place): place is Place => !!place)
// 将当前地点置顶，复用热门列表的位置，不单独保存访问历史。
const popular = computed(() => {
  const current = locationFor(props.current)
  return current
    ? [current, ...defaults.filter((p) => p.code !== current.code)].slice(0, defaults.length)
    : defaults
})
watch([query, selected], () => body.value?.closest('.modal-body')?.scrollTo(0, 0), { flush: 'post' })
/**
 * 切换行政层级并退出搜索状态。
 * @param code 要浏览的行政区代码
 */
function browse(code: string) {
  query.value = ''
  selected.value = code
}
/**
 * 选择可预报地点，或进入下一级目录。
 * @param place 目录条目，含行政区代码和业务查询键
 */
function choose(place: Place) {
  if (place.selectable) emit('select', place.key)
  else browse(place.code)
}
</script>
<template>
  <BaseModal title="选择拍摄地点" class="location-dialog" @close="emit('close')">
    <template #toolbar>
      <label class="find"
        ><Search :size="17" /><input
          v-model="query"
          type="search"
          placeholder="城市、区县、拼音或首字母"
          aria-label="搜索地点"
          autocomplete="off"
          maxlength="50"
      /></label>
    </template>
    <div ref="body" class="picker">
      <template v-if="query.trim()">
        <div class="results">
          <div v-for="p in results" :key="p.code" class="result">
            <button @click="choose(p)">
              <span
                >{{ p.name
                }}<small>{{
                  pathTo(p)
                    .slice(0, -1)
                    .map((a) => a.short)
                    .join(' · ') || (p.selectable ? '全市参考点' : '选择下级地区')
                }}</small></span
              ><Check v-if="p.key === props.current" :size="16" />
            </button>
            <button
              v-if="p.selectable && childrenOf(p.code).length"
              class="lower"
              @click="browse(p.code)"
            >
              选区县<ChevronRight :size="14" />
            </button>
          </div>
          <p v-if="!results.length" class="muted">没有匹配的地点，试试上级城市或区县名。</p>
        </div>
      </template>
      <template v-else>
        <template v-if="!parent">
          <h3>热门城市</h3>
          <div class="grid popular" role="group" aria-label="热门城市">
            <button
              v-for="p in popular"
              :key="p.code"
              :class="{ here: p.key === current }"
              @click="choose(p)"
            >
              {{ p.short }}
            </button>
          </div>
          <h3>按省市区县选择</h3>
        </template>
        <div v-else class="crumbs">
          <button @click="browse('')">全国</button>
          <template v-for="p in crumbs" :key="p.code"
            ><ChevronRight :size="15" /><button :disabled="p.code === selected" @click="browse(p.code)">
              {{ p.short }}
            </button></template
          >
        </div>
        <button v-if="parent?.selectable" class="direct" @click="choose(parent)">
          <MapPin :size="16" />查看{{ parent.name }}预报<ChevronRight :size="15" />
        </button>
        <div class="grid" :class="{ deep: parent }">
          <button
            v-for="p in childrenOf(selected)"
            :aria-label="childrenOf(p.code).length ? '浏览' + p.name : p.name"
            :key="p.code"
            :class="{ here: p.key === current }"
            @click="childrenOf(p.code).length ? browse(p.code) : choose(p)"
          >
            {{ parent ? p.name : p.short }}<ChevronRight v-if="childrenOf(p.code).length" :size="12" />
          </button>
        </div>
      </template>
    </div>
    <template #actions><small>按所选地区的参考点预报，实际机位的天气可能不同。</small></template>
  </BaseModal>
</template>
<style scoped>
.location-dialog {
  width: min(94vw, 540px);
}
.picker {
  min-height: 216px;
  display: flow-root;
}
.find,
.direct,
.crumbs,
.result,
.result button,
.grid button {
  display: flex;
  align-items: center;
}
.find {
  background: #f6f6f7;
  border-radius: var(--radius-control);
  padding: 0 13px;
  gap: 9px;
  color: var(--muted);
}
.find input {
  border: none;
  min-width: 0;
  width: 100%;
  font-size: 16px;
  height: 44px;
  background: transparent;
  outline: none;
  color: var(--ink);
}
.find:focus-within {
  box-shadow: inset 0 0 0 1px #c2bdb8;
}
.picker > h3:first-child {
  margin-top: 9px;
}
h3 {
  font-size: 13px;
  margin: 19px 0 9px;
  color: var(--muted);
  font-weight: 500;
}
.grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 7px;
}
.grid.deep {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}
.grid button {
  justify-content: center;
  font-size: 14px;
  min-height: 39px;
  padding: 6px 3px;
  border-radius: var(--radius-control);
  background: #f7f7f8;
}
.grid svg {
  color: #9696a1;
}
.grid .here,
.direct {
  background: #fff1e8;
  color: #ab4324;
}
.crumbs {
  gap: 6px;
  flex-wrap: wrap;
  margin: 4px 0 14px;
  font-size: 14px;
  color: var(--muted);
}
.crumbs button:disabled {
  opacity: 1;
  color: var(--ink);
  font-weight: 600;
}
.direct {
  gap: 6px;
  width: 100%;
  padding: 12px;
  border-radius: var(--radius-control);
  margin-bottom: 14px;
  font-size: 14px;
}
.direct svg:last-child {
  margin-left: auto;
}
.result {
  border-bottom: 1px solid var(--border);
}
.result button:first-child {
  flex: 1;
  text-align: left;
  justify-content: space-between;
  padding: 11px 0;
}
.result small {
  display: block;
  font-size: 12px;
}
.lower {
  font-size: 13px;
  color: var(--muted);
  padding: 12px 0 12px 14px;
}
@media (max-width: 480px) {
  .grid button {
    font-size: 13px;
  }
  .grid.deep {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 370px) {
  .grid:not(.popular) {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
@media (min-width: 781px) {
  .location-dialog {
    width: min(94vw, 680px);
  }
  .grid {
    grid-template-columns: repeat(6, minmax(0, 1fr));
    gap: 10px;
  }
  .grid.deep {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}
</style>
