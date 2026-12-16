<script setup lang="ts">
import { computed } from 'vue'
import { useDashboardStore } from '../stores/dashboard'

const props = defineProps<{ modelValue: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: boolean] }>()
const dashboard = useDashboardStore()
const visible = computed({ get: () => props.modelValue, set: (value) => emit('update:modelValue', value) })

function time(value: string): string { return new Date(value).toLocaleString('zh-CN', { hour12: false }) }
</script>

<template>
  <el-drawer :model-value="visible" title="告警中心" size="440px" @update:model-value="visible = $event">
    <div v-if="!dashboard.alerts.length" class="empty-state">当前仓库暂无告警</div>
    <div v-for="alert in dashboard.alerts" :key="alert.alert_id" class="alert-row" :class="{ unread: !alert.read }">
      <span class="alert-level" :class="alert.level" />
      <div class="alert-content">
        <p>{{ alert.message }}</p>
        <div class="alert-meta">{{ alert.code }} · {{ alert.warehouse_id }} · {{ time(alert.created_at) }}</div>
      </div>
      <div class="alert-actions">
        <el-tag v-if="!alert.read" size="small" type="warning">未读</el-tag>
        <el-button v-if="!alert.read" link type="primary" size="small" @click="dashboard.markAlertRead(alert.alert_id)">标为已读</el-button>
      </div>
    </div>
  </el-drawer>
</template>
