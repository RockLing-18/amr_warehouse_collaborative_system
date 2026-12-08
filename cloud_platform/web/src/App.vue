<script setup lang="ts">
import { onBeforeUnmount } from 'vue'
import { useRouter } from 'vue-router'
import { useDashboardStore } from './stores/dashboard'

const router = useRouter()
const dashboard = useDashboardStore()
router.afterEach(() => dashboard.stop())
onBeforeUnmount(() => dashboard.stop())
</script>

<template>
  <RouterView />
</template>
