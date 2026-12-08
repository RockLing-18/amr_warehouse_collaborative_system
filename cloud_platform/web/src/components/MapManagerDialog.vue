<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import type { UploadFile } from 'element-plus'
import { useDashboardStore } from '../stores/dashboard'
import { useAuthStore } from '../stores/auth'
import type { MapVersion } from '../types/models'

const props = defineProps<{ modelValue: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: boolean] }>()
const dashboard = useDashboardStore()
const auth = useAuthStore()
const visible = computed({ get: () => props.modelValue, set: (value) => emit('update:modelValue', value) })
const versions = ref<MapVersion[]>([])
const loading = ref(false)
const uploading = ref(false)
const file = ref<File>()
const fileList = ref<UploadFile[]>([])
const mapVersion = ref('')
const builtAt = ref('')
const notes = ref('')

async function load(): Promise<void> {
  loading.value = true
  try { versions.value = await dashboard.mapVersions() }
  catch (error) { ElMessage.error(error instanceof Error ? error.message : '版本加载失败') }
  finally { loading.value = false }
}

watch(visible, async (open) => { if (open) await load() })
onMounted(() => { if (visible.value) void load() })

async function upload(): Promise<void> {
  if (!file.value) return
  if (file.value.size > 50 * 1024 * 1024) { ElMessage.warning('地图包不能超过 50 MB'); return }
  uploading.value = true
  try {
    const result = await dashboard.uploadMap(file.value, mapVersion.value || undefined, builtAt.value ? new Date(builtAt.value).toISOString() : undefined, notes.value || undefined)
    ElMessage.success(result.deduplicated ? '地图已存在，未重复创建版本' : '地图已上传，等待 Edge 同步')
    visible.value = false
    await load()
  } catch (error) { ElMessage.error(error instanceof Error ? error.message : '地图上传失败') }
  finally { uploading.value = false }
}

async function activate(version: MapVersion): Promise<void> {
  try {
    await ElMessageBox.confirm(`确认回滚到 ${version.map_version}？Edge 收到通知后会重新校验并应用。`, '地图回滚', { type: 'warning' })
    await dashboard.activateMap(version.map_version)
    ElMessage.success('回滚通知已发送')
    await load()
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') ElMessage.error(error instanceof Error ? error.message : '回滚失败')
  }
}
</script>

<template>
  <el-dialog :model-value="visible" title="地图版本" width="720px" @update:model-value="visible = $event">
    <el-tabs>
      <el-tab-pane label="版本与回滚">
        <div v-loading="loading">
          <div v-for="version in versions" :key="version.map_version" class="version-item">
            <span class="tag" :class="version.state === 'active' ? 'success' : ''">{{ version.state === 'active' ? '当前' : '历史' }}</span>
            <div class="version-info">
              <code>{{ version.map_version }}</code>
              <span class="sub">{{ version.source }} · {{ version.size_bytes ? (version.size_bytes / 1024 / 1024).toFixed(1) + ' MB' : '' }}</span>
            </div>
            <el-button size="small" :disabled="version.state === 'active' || !auth.canWrite" @click="activate(version)">回滚</el-button>
          </div>
          <el-empty v-if="!loading && !versions.length" description="暂无地图版本" />
        </div>
      </el-tab-pane>
      <el-tab-pane label="上传地图包">
        <el-alert title="zip 需含 map.yaml / map.pgm / zones.yaml / stations.yaml；traffic_gates.yaml 可选。上传后由 Edge 自动接收。" type="warning" :closable="false" show-icon style="margin-bottom:16px" />
        <el-upload v-model:file-list="fileList" :auto-upload="false" :limit="1" accept=".zip" :on-change="(uploadFile: UploadFile) => file = uploadFile.raw">
          <el-button>选择地图 zip</el-button>
        </el-upload>
        <div class="form-field" style="margin-top:16px"><label>地图版本（可选）</label><el-input v-model="mapVersion" placeholder="缺省由 Cloud 生成" /></div>
        <div class="form-field"><label>构建时间（可选）</label><el-date-picker v-model="builtAt" type="datetime" value-format="YYYY-MM-DDTHH:mm:ssZ" style="width:100%" /></div>
        <div class="form-field"><label>备注</label><el-input v-model="notes" maxlength="200" /></div>
        <el-button type="primary" :loading="uploading" :disabled="!file || !auth.canWrite" @click="upload">上传并通知 Edge</el-button>
      </el-tab-pane>
    </el-tabs>
  </el-dialog>
</template>
