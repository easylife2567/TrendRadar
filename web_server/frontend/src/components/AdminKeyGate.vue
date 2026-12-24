<script setup>
/*
 * 公开只读模式下的管理密钥提示门禁（仅当受保护端点返回 401 时展示）
 * 避免公网访客误点运维/私密页面时出现刺眼红框，支持直接输入管理 X-API-Key 解锁。
 */
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { getStoredApiKey, setStoredApiKey, toast } from '../api/client'
import { useI18n } from '../composables/useI18n'

const emit = defineEmits(['unlocked'])
const { t } = useI18n()
const router = useRouter()

const keyInput = ref(getStoredApiKey())

function submitKey() {
  const val = keyInput.value.trim()
  if (!val) return
  setStoredApiKey(val)
  toast(t('system.keySaved'), { type: 'success' })
  emit('unlocked')
}
</script>

<template>
  <div class="card gate">
    <div class="gate-badge">🔒 {{ t('auth.badge') }}</div>
    <h2 class="gate-title">{{ t('auth.title') }}</h2>
    <p class="gate-desc">{{ t('auth.desc') }}</p>
    <form class="gate-form" @submit.prevent="submitKey">
      <input
        v-model="keyInput"
        class="input"
        type="password"
        autocomplete="off"
        :placeholder="t('system.keyPlaceholder')"
        :aria-label="t('topbar.apikey')"
      />
      <button class="btn btn-primary" type="submit">{{ t('auth.unlock') }}</button>
      <button class="btn btn-secondary" type="button" @click="router.push('/daily')">
        {{ t('auth.backToDaily') }}
      </button>
    </form>
  </div>
</template>

<style scoped>
.gate {
  max-width: 560px;
  margin: var(--sp-8) auto;
  padding: var(--sp-6);
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}

.gate-badge {
  display: inline-flex;
  align-items: center;
  align-self: flex-start;
  padding: 2px 10px;
  border-radius: var(--radius-pill);
  font-size: var(--text-xs);
  color: var(--sem-info);
  border: 1px solid var(--sem-info);
}

.gate-title {
  font-size: var(--text-lg);
}

.gate-desc {
  margin: 0;
  color: var(--text-secondary);
  font-size: var(--text-sm);
}

.gate-form {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-2);
  margin-top: var(--sp-2);
}

.gate-form .input {
  flex: 1;
  min-width: 200px;
}
</style>
