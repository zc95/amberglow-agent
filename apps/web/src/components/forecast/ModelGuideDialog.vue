<script setup lang="ts">
import BaseModal from '../base/BaseModal.vue'
defineEmits<{ close: [] }>()
</script>

<template>
  <BaseModal title="预报模式怎么选？" @close="$emit('close')">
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
  </BaseModal>
</template>
