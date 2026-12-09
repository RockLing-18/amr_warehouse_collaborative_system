<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { useDashboardStore } from '../stores/dashboard'
import type { TaskCreateRequest } from '../types/models'
import { createClientRequestId, normalizeGoods, robotAvailability, validateTaskDraft } from '../utils/task'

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
const ROBOT_STATE_LABELS: Record<string, string> = {
  IDLE: '空闲', CARRYING: '搬运中', LOADING: '装货中', UNLOADING: '卸货中',
  CHARGING: '充电中', CHARGED: '已充电', ERROR: '异常', INTERRUPTED: '已中断',
}
// 不再整批过滤掉不可用 AMR：全部列出，逐台禁用并说明原因（离线 / 异常 / 任务中），
// 低电与充电仅作提示，仍允许选用。
const robotOptions = computed(() => dashboard.robots.map((robot) => ({ robot, ...robotAvailability(robot) })))
const selectableCount = computed(() => robotOptions.value.filter((option) => !option.disabled).length)
function optionLabel(option: { robot: { state: string }; hint: string }): string {
  return option.hint || ROBOT_STATE_LABELS[option.robot.state] || option.robot.state
}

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
  // 选中后 AMR 可能变离线/异常，提交前再过滤一次，避免把不可用的车下发给 Edge。
  const allowed = new Set(robotOptions.value.filter((option) => !option.disabled).map((option) => option.robot.robot_id))
  const payload = { ...draft, robot_ids: draft.robot_ids.filter((id) => allowed.has(id)), goods: normalizeGoods(draft.goods) }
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
        <el-checkbox v-for="option in robotOptions" :key="option.robot.robot_id" :value="option.robot.robot_id" :disabled="option.disabled" border :title="option.hint || undefined">
          {{ option.robot.robot_id }} · {{ optionLabel(option) }} · {{ Math.round(option.robot.battery) }}%
        </el-checkbox>
      </el-checkbox-group>
      <div v-if="!robotOptions.length" class="form-hint">当前仓库没有上报机器人数据。</div>
      <div v-else-if="!selectableCount" class="form-hint">当前没有可参与任务的 AMR（离线、异常或正在执行任务），请稍后再试或切换仓库。</div>
      <div v-else class="form-hint">灰显的 AMR 当前不可参与；低电量与充电中仅作提示，仍可选用。</div>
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
