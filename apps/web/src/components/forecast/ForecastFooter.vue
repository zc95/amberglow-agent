<script setup lang="ts">
defineProps<{ notice: string; visible: boolean }>()
</script>

<template>
  <footer v-if="visible" class="wrap">
    <span>
      <span class="source-label">气象数据 </span>
      <a href="https://open-meteo.com/" target="_blank" rel="noopener">Open-Meteo</a>
      · GFS / ECMWF IFS ·
      <a href="https://ads.atmosphere.copernicus.eu/" target="_blank" rel="noopener">CAMS Global</a>
    </span>
    <span>本站插值与评估 · 太阳位置 Astral · 北京时间 UTC+8</span>
  </footer>
  <Transition name="toast"
    ><div class="toast" v-if="notice" role="status">{{ notice }}</div></Transition
  >
</template>
