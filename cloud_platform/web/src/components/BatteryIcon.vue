<script setup lang="ts">
import { computed } from 'vue'

const props = withDefaults(defineProps<{
  level: number
  charging?: boolean
  size?: number
}>(), { charging: false, size: 16 })

const clamped = computed(() => Math.max(0, Math.min(100, props.level)))
const tone = computed(() => clamped.value < 20 ? 'low' : clamped.value < 40 ? 'mid' : 'ok')
// CSS 变量在 SVG 的 fill「属性」里不会被解析，必须走 inline style。
const fillColor = computed(() => tone.value === 'low' ? 'var(--err)' : tone.value === 'mid' ? 'var(--warn)' : 'var(--ok)')
const fillWidth = computed(() => (16 * clamped.value / 100).toFixed(2))
const height = computed(() => Math.round(props.size * 14 / 24))
</script>

<template>
  <!-- 纯装饰：语义由外层的 title / aria-label / 文字标签承担，避免读屏重复播报。 -->
  <svg class="battery-icon" :width="size" :height="height" viewBox="0 0 24 14"
       xmlns="http://www.w3.org/2000/svg" aria-hidden="true" focusable="false">
    <rect x="1" y="2" width="19" height="10" rx="2.2" fill="none" stroke="currentColor" stroke-width="1.5" />
    <rect x="21" y="5" width="2" height="4" rx="0.9" fill="currentColor" />
    <rect x="3" y="4" :width="fillWidth" height="6" rx="1" :style="{ fill: fillColor }" />
    <path v-if="charging" d="M12.6 2.7 L8.9 8.1 h2.7 l-0.8 3.2 3.8-5.6 h-2.7 z"
          fill="#fff" stroke="rgba(0,0,0,.4)" stroke-width="0.6" stroke-linejoin="round" paint-order="stroke fill" />
  </svg>
</template>

<style scoped>
.battery-icon { display: inline-block; flex: none; vertical-align: middle; }
</style>
