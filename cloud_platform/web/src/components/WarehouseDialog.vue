<script setup lang="ts">
import { computed } from 'vue'
import { useDashboardStore } from '../stores/dashboard'

const props = defineProps<{ modelValue: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: boolean] }>()
const dashboard = useDashboardStore()
const visible = computed({ get: () => props.modelValue, set: (value) => emit('update:modelValue', value) })

async function choose(id: string): Promise<void> {
  await dashboard.selectWarehouse(id)
  visible.value = false
}
</script>

<template>
  <el-dialog :model-value="visible" title="选择仓库" width="760px" @update:model-value="visible = $event">
    <el-alert title="仓库由 Edge 自注册产生，无需人工录入。所有操作必须先选定仓库。" type="info" :closable="false" show-icon />
    <div class="warehouse-grid">
      <button v-for="warehouse in dashboard.warehouses" :key="warehouse.warehouse_id" class="warehouse-card" :class="{ current: warehouse.warehouse_id === dashboard.selectedWarehouseId, offline: warehouse.status === 'offline' }" @click="choose(warehouse.warehouse_id)">
        <h3>{{ warehouse.display_name }}</h3>
        <p>{{ warehouse.warehouse_id }}</p>
        <p>机器人 {{ warehouse.online_robot_count }} / {{ warehouse.robot_count }} 在线</p>
        <p v-if="warehouse.status_reason">离线原因：{{ warehouse.status_reason }}</p>
        <span class="tag" :class="warehouse.status === 'online' ? 'success' : 'error'">{{ warehouse.status === 'online' ? '在线' : '离线' }}</span>
      </button>
    </div>
  </el-dialog>
</template>
