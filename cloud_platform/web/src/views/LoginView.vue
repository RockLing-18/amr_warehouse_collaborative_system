<script setup lang="ts">
import { onMounted, reactive } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useAuthStore } from '../stores/auth'

const auth = useAuthStore()
const router = useRouter()
const route = useRoute()
const form = reactive({ username: 'admin', password: '' })

onMounted(async () => {
  await auth.restore()
  if (auth.isAuthenticated) await router.replace(route.query.redirect as string || '/')
})

async function submit(): Promise<void> {
  if (!form.username.trim() || !form.password) {
    auth.error = '请输入用户名与口令'
    return
  }
  if (await auth.login(form.username.trim(), form.password)) {
    ElMessage.success('登录成功')
    await router.replace(typeof route.query.redirect === 'string' ? route.query.redirect : '/')
  }
}
</script>

<template>
  <main class="login-page">
    <section class="login-card">
      <div class="brand"><span class="logo">A</span><span>AMR 仓储协同系统</span></div>
      <h1 class="login-title">Cloud 控制台</h1>
      <p class="login-subtitle">仓库、机器人与任务统一管理</p>
      <div v-if="auth.isDemo" class="demo-notice">当前为演示模式，使用内置数据，不会连接真实 Cloud。设置 <code>VITE_API_MODE=api</code> 可切换真实服务。</div>
      <form v-else @submit.prevent="submit">
        <div class="form-field">
          <label for="username">用户名</label>
          <el-input id="username" v-model="form.username" autocomplete="username" maxlength="64" />
        </div>
        <div class="form-field">
          <label for="password">口令</label>
          <el-input id="password" v-model="form.password" type="password" show-password autocomplete="current-password" maxlength="128" @keyup.enter="submit" />
        </div>
        <p v-if="auth.error" class="form-error" role="alert">{{ auth.error }}</p>
        <el-button type="primary" native-type="submit" :loading="auth.busy" style="width:100%;margin-top:8px">登录</el-button>
      </form>
    </section>
  </main>
</template>
