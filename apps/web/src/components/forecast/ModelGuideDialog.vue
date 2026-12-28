<script setup lang="ts">
import BaseModal from '../base/BaseModal.vue'
defineEmits<{ close: [] }>()
</script>

<template>
  <BaseModal title="预报模式怎么选？" @close="$emit('close')">
    <dl>
      <dt>GFS（美国）</dt>
      <dd>日常查看用默认模式，先挑出值得拍的场次。</dd>
      <dt>ECMWF（欧洲）</dt>
      <dd>准备早起或专程出发时，切到这个模式对照同一场预报。</dd>
    </dl>
    <p>
      <strong>两套预报不一致时</strong><br />
      两套模式各自计算云量和风速。如果只有一套看好，建议临出发前再确认一次。
    </p>
    <p class="sub">
      切换模式会更新指数、拍摄建议、地图和逐时云量。气溶胶和能见度来自独立数据源，不随模式切换。
    </p>
  </BaseModal>
</template>

<style scoped>
dl {
  display: grid;
  grid-template-columns: max-content 1fr;
  gap: 14px 12px;
  margin: 0 0 16px;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--border);
}
dt {
  color: var(--ink);
  font-weight: 600;
}
dd {
  margin: 0;
}
@media (max-width: 360px) {
  dl {
    grid-template-columns: 1fr;
    row-gap: 2px;
  }
  dd + dt {
    margin-top: 10px;
  }
}
</style>
