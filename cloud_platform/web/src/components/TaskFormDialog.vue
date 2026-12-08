<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { useDashboardStore } from '../stores/dashboard'
import type { TaskCreateRequest } from '../types/models'
import { createClientRequestId, normalizeGoods, validateTaskDraft } from '../utils/task'

const props = defineProps<{ modelValue: boolean; warehouseId: string }>()
const emit = defineEmits<{ 'update:modelValue': [value: boolean]; created: [] }>()
const dashboard = useDashboardStore()
const visible = computed({ get: () => props.modelValue, set: (value) => emit('update:modelValue', value) })
const clientRequestId = ref(createClientRequestId())
const errors = ref<Record<string, string>>({})
const draft = reactive({
  task_type: 'LOAD' as TaskCreateRequest['task_type'],
  robot_ids: [] as string[],
  goods: [{ goods_id: '', goods_name: '', quantity: 1 }],
  unload_zone_priority: false,
  note: '',
})
const catalog = computed(() => dashboard.mapMeta?.goods_catalog ?? [])
const goodsOptions = computed(() => catalog.value.map((item) => ({ label: `${item.goods_name ?? item.goods_id}（${item.goods_id}）`, value: item.goods_id })))
const availableRobots = computed(() => dashboard.robots.filter((robot) => !robot.stale && ['IDLE', 'CHARGING', 'CHARGED'].includes(robot.state)))

watch(visible, (open) => {
  if (!open) return
  clientRequestId.value = createClientRequestId()
  draft.task_type = 'LOAD'; draft.robot_ids = []; draft.goods = [{ goods_id: '', goods_name: '', quantity: 1 }]
  draft.unload_zone_priority = false; draft.note = ''; errors.value = {}
})
watch(() => props.warehouseId, () => { visible.value = false })

function addRow(): void { draft.goods.push({ goods_id: '', goods_name: '', quantity: 1 }) }
function removeRow(index: number): void { if (draft.goods.length > 1) draft.goods.splice(index, 1) }
function onGoodsChange(index: number): void {
  const selected = draft.goods[index]
  selected.goods_name = catalog.value.find((item) => item.goods_id === selected.goods_id)?.goods_name ?? ''
}

async function submit(): Promise<void> {
  const payload = { ...draft, goods: normalizeGoods(draft.goods) }
  errors.value = validateTaskDraft(payload, catalog.value.map((item) => item.goods_id))
  if (Object.keys(errors.value).length) return
  try {
    const task = await dashboard.createTask({ ...payload, client_request_id: clientRequestId.value })
    ElMessage.success(`任务 ${task.task_id} 已下发`)
    visible.value = false
    emit('created')
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '任务下发失败')
  }
}
</script>

<template>
  <el-dialog :model-value="visible" title="新建任务" width="600px" :close-on-click-modal="false" @update:model-value="visible = $event">
    <el-alert title="目的地由 goods_id + task_type 推导；robot_ids 必选，不支持自动选机。" type="info" :closable="false" show-icon style="margin-bottom:18px" />
    <div class="form-field">
      <label>任务类型</label>
      <el-radio-group v-model="draft.task_type">
        <el-radio-button value="LOAD">装货 LOAD</el-radio-button>
        <el-radio-button value="UNLOAD">卸货 UNLOAD</el-radio-button>
      </el-radio-group>
    </div>
    <div class="form-field">
      <label>参与 AMR <span style="color:var(--err)">*</span></label>
      <el-checkbox-group v-model="draft.robot_ids">
        <el-checkbox v-for="robot in availableRobots" :key="robot.robot_id" :value="robot.robot_id" border>
          {{ robot.robot_id }} · {{ robot.state }} · {{ Math.round(robot.battery) }}%
        </el-checkbox>
      </el-checkbox-group>
      <div v-if="!availableRobots.length" class="form-hint">当前没有可用 AMR（仅展示未过期且处于 IDLE/CHARGING/CHARGED 的车辆）。</div>
      <div v-if="errors.robot_ids" class="form-error">{{ errors.robot_ids }}</div>
    </div>
    <div class="form-field">
      <label>货物 <span style="color:var(--err)">*</span></label>
      <div v-for="(row, index) in draft.goods" :key="index" class="goods-row">
        <el-select v-model="row.goods_id" placeholder="选择货物" filterable @change="onGoodsChange(index)">
          <el-option v-for="option in goodsOptions" :key="option.value" :label="option.label" :value="option.value" />
        </el-select>
        <el-input-number v-model="row.quantity" :min="1" :max="999999" :precision="0" controls-position="right" style="width:100%" />
        <el-button :disabled="draft.goods.length === 1" circle @click="removeRow(index)">−</el-button>
      </div>
      <el-button size="small" @click="addRow">+ 添加一行货物</el-button>
      <div class="form-hint">数量不做库存校验；同一货物不可重复。</div>
      <div v-if="errors.goods" class="form-error">{{ errors.goods }}</div>
    </div>
    <div class="form-field">
      <label>备注</label>
      <el-input v-model="draft.note" maxlength="200" show-word-limit placeholder="可选" />
    </div>
    <template #footer>
      <el-button @click="visible = false">取消</el-button>
      <el-button type="primary" :loading="dashboard.submitting" :disabled="dashboard.writesBlocked" @click="submit">下发任务</el-button>
    </template>
  </el-dialog>
</template>
