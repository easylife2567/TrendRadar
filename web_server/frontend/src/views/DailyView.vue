<script setup>
/*
 * 每日热点全景 /daily/:date?（一期对外公开核心页面）
 * 六大板块：
 *   1. 全景 KPI + 采集健康角标 + AI 深度分析 5 板块（无快照时优雅降级到原静态报告或窗口期提示）
 *   2. 跨平台同题事件榜（共振平台徽章、最高排名、在榜时长、AI 标签、迷你趋势线、RankHistoryDrawer）
 *   3. 24h 热度节奏与冲榜轨迹（Top 8 倒序 Y 轴折线 + 24h×平台热力矩阵）
 *   4. AI 筛选重点主题分布（标签柱图 + 标签过滤查看高相关度热榜与 RSS 条目）
 *   5. 来源格局与关键词共现（热榜 vs RSS 平台贡献 + 当日关键词共现）
 *   6. 异动信号区（编辑改标题列表 + 新晋飙升榜）
 */
import { computed, defineAsyncComponent, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, setPublicReadonlyMode } from '../api/client'
import { useI18n } from '../composables/useI18n'
import { hhmm } from '../utils/time'
import AiBadge from '../components/AiBadge.vue'
import EmptyState from '../components/EmptyState.vue'
import RankHistoryDrawer from '../components/RankHistoryDrawer.vue'

const TrendChart = defineAsyncComponent(() => import('../components/TrendChart.vue'))

const route = useRoute()
const router = useRouter()
const { t } = useI18n()

const loading = ref(true)
const errorState = ref(null)
const dates = ref([]) // 降序 YYYY-MM-DD
const overview = ref(null)

const healthExpanded = ref(false)
const activePeriodKey = ref('')
const eventFilter = ref('all') // all | multi
const selectedTag = ref('')

// RankHistoryDrawer
const drawer = ref({ open: false, item: null })

// 原静态报告安全 Blob 预览弹窗
const legacyModal = ref({ open: false, loading: false, blobUrl: '' })

// 图表引用（用于导出 PNG）
const tracksChartRef = ref(null)
const heatmapChartRef = ref(null)
const aiFilterChartRef = ref(null)
const sourceChartRef = ref(null)

const currentDate = computed(() => overview.value?.date || route.params.date || '')

const dateIndex = computed(() => dates.value.indexOf(currentDate.value))
const prevDate = computed(() => {
  // dates 降序，索引 +1 为更早的一天
  if (dateIndex.value < 0 || dateIndex.value + 1 >= dates.value.length) return ''
  return dates.value[dateIndex.value + 1]
})
const nextDate = computed(() => {
  if (dateIndex.value <= 0) return ''
  return dates.value[dateIndex.value - 1]
})

async function loadDates() {
  try {
    const res = await api.get('/api/system/dates', { silent: true })
    const list = Array.isArray(res) ? res : res?.dates || []
    dates.value = [...list].sort().reverse()
  } catch {
    dates.value = []
  }
}

async function loadOverview(target) {
  loading.value = true
  errorState.value = null
  const slug = target || 'latest'
  try {
    const data = await api.get(`/api/daily/${encodeURIComponent(slug)}/overview`, { silent: true })
    overview.value = data
    if (data?.access) {
      setPublicReadonlyMode(Boolean(data.access.readonly_public))
    }
    const ai = data?.ai_analysis
    activePeriodKey.value = ai?.latest_period || ''
    const tags = data?.ai_filter?.tags || []
    selectedTag.value = tags.length ? tags[0].tag : ''
    if (!dates.value.length && data?.date) {
      dates.value = [data.date]
    }
  } catch (err) {
    overview.value = null
    errorState.value = err
  } finally {
    loading.value = false
  }
}

function goToDate(dateStr) {
  if (!dateStr || dateStr === currentDate.value) return
  router.push(`/daily/${dateStr}`)
}

onMounted(async () => {
  await Promise.all([loadDates(), loadOverview(route.params.date)])
})

watch(
  () => route.params.date,
  (newDate) => {
    loadOverview(newDate)
  }
)

/* ---- 采集健康 ---- */
const health = computed(() => overview.value?.source_health || null)
const healthPct = computed(() => {
  if (!health.value) return 100
  return Math.round((health.value.overall_success_rate ?? 1) * 1000) / 10
})
const healthDotColor = computed(() => {
  if (healthPct.value >= 95) return 'var(--sem-pos)'
  if (healthPct.value >= 80) return 'var(--sem-warn)'
  return 'var(--sem-crit)'
})
const degradedSources = computed(() => health.value?.degraded_sources || [])

/* ---- AI 深度分析 ---- */
const aiAnalysis = computed(() => overview.value?.ai_analysis || null)
const periodList = computed(() => {
  const periods = aiAnalysis.value?.periods || {}
  return Object.values(periods).sort((a, b) =>
    String(b.generated_at || '').localeCompare(String(a.generated_at || ''))
  )
})
const activeAnalysis = computed(() => {
  const periods = aiAnalysis.value?.periods || {}
  if (activePeriodKey.value && periods[activePeriodKey.value]) {
    return periods[activePeriodKey.value]
  }
  return aiAnalysis.value?.latest || null
})
const aiSections = computed(() => {
  const cur = activeAnalysis.value
  if (!cur) return []
  return [
    { key: 'core_trends', title: t('daily.aiCoreTrends'), content: cur.core_trends },
    { key: 'sentiment_controversy', title: t('daily.aiSentiment'), content: cur.sentiment_controversy },
    { key: 'signals', title: t('daily.aiSignals'), content: cur.signals },
    { key: 'rss_insights', title: t('daily.aiRssInsights'), content: cur.rss_insights },
    { key: 'outlook_strategy', title: t('daily.aiOutlook'), content: cur.outlook_strategy },
  ].filter((s) => s.content && s.content.trim())
})
const legacyReport = computed(() => overview.value?.legacy_report || { available: false })

async function openLegacyPreview() {
  if (!legacyReport.value?.url) return
  if (legacyModal.value.blobUrl) URL.revokeObjectURL(legacyModal.value.blobUrl)
  legacyModal.value = { open: true, loading: true, blobUrl: '' }
  try {
    const blob = await api.blob(legacyReport.value.url)
    legacyModal.value.blobUrl = URL.createObjectURL(blob)
  } finally {
    legacyModal.value.loading = false
  }
}

function closeLegacyPreview() {
  if (legacyModal.value.blobUrl) URL.revokeObjectURL(legacyModal.value.blobUrl)
  legacyModal.value = { open: false, loading: false, blobUrl: '' }
}

async function downloadLegacyReport() {
  if (!legacyReport.value?.download_url) return
  const blob = await api.blob(legacyReport.value.download_url)
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `trendradar-${currentDate.value}.html`
  link.click()
  URL.revokeObjectURL(url)
}

onUnmounted(() => {
  if (legacyModal.value.blobUrl) URL.revokeObjectURL(legacyModal.value.blobUrl)
})

/* ---- 事件榜 ---- */
const filteredEvents = computed(() => {
  const list = overview.value?.events || []
  return eventFilter.value === 'multi' ? list.filter((e) => e.is_multi_platform) : list
})

function fmtDuration(mins) {
  if (!mins || mins <= 0) return '<15m'
  if (mins < 60) return `${mins}m`
  const h = Math.floor(mins / 60)
  const m = mins % 60
  return m ? `${h}h${m}m` : `${h}h`
}

function buildSparklinePaths(points) {
  if (!Array.isArray(points) || points.length < 2) return []
  const valid = points.filter((v) => v !== null && v !== undefined)
  if (!valid.length) return []
  const maxRank = Math.max(10, ...valid)
  const minRank = Math.min(1, ...valid)
  const span = Math.max(1, maxRank - minRank)
  const width = 96
  const height = 28
  const pad = 3

  const segments = []
  let cur = []
  points.forEach((v, idx) => {
    if (v === null || v === undefined) {
      if (cur.length) {
        segments.push(cur)
        cur = []
      }
      return
    }
    const x = pad + (idx / Math.max(1, points.length - 1)) * (width - pad * 2)
    // 排名 1 在上方
    const y = pad + ((v - minRank) / span) * (height - pad * 2)
    cur.push(`${x.toFixed(1)},${y.toFixed(1)}`)
  })
  if (cur.length) segments.push(cur)
  return segments.map((seg) => seg.join(' '))
}

function openEventDrawer(ev) {
  if (!ev?.event_id) return
  drawer.value = { open: true, item: { id: ev.event_id, title: ev.title } }
}

function openNewsIdDrawer(newsId, title) {
  if (!newsId) return
  drawer.value = { open: true, item: { id: newsId, title } }
}

/* ---- 24h Top 8 轨迹图 ---- */
const topTracksOption = computed(() => {
  const tl = overview.value?.timeline
  const times = tl?.crawl_times || []
  const tracks = tl?.top_tracks || []
  if (!times.length || !tracks.length) return null
  return {
    grid: { left: 42, right: 16, top: 44, bottom: 28, containLabel: true },
    legend: {
      top: 0,
      type: 'scroll',
    },
    tooltip: { trigger: 'axis' },
    xAxis: {
      type: 'category',
      data: times.map((ct) => hhmm(ct)),
    },
    yAxis: {
      type: 'value',
      inverse: true,
      min: 1,
    },
    series: tracks.map((tr) => ({
      type: 'line',
      name: tr.title.length > 14 ? `${tr.title.slice(0, 14)}…` : tr.title,
      data: tr.ranks,
      smooth: 0.25,
      connectNulls: false, // 脱榜断点不连线
      symbolSize: 4,
      lineStyle: { width: 2 },
    })),
  }
})

/* ---- 24h × 平台热力矩阵 ---- */
const heatmapOption = computed(() => {
  const hm = overview.value?.timeline?.heatmap
  if (!hm?.platforms?.length || !hm?.matrix?.length) return null
  return {
    grid: { left: 72, right: 20, top: 16, bottom: 44, containLabel: true },
    tooltip: {
      position: 'top',
      formatter: (p) => {
        const [hIdx, pIdx, cnt] = p.value
        const pname = hm.platforms[pIdx]?.name || ''
        return `${pname} · ${hm.hours[hIdx]}<br/>${cnt}`
      },
    },
    xAxis: {
      type: 'category',
      data: hm.hours.map((h) => h.slice(0, 2)),
      splitArea: { show: true },
    },
    yAxis: {
      type: 'category',
      data: hm.platforms.map((p) => p.name),
      splitArea: { show: true },
    },
    visualMap: {
      min: 0,
      max: Math.max(1, hm.max_count || 1),
      calculable: false,
      orient: 'horizontal',
      left: 'center',
      bottom: 0,
      itemWidth: 12,
      itemHeight: 120,
      inRange: {
        color: ['#1d222c', '#312e81', '#4f46e5', '#818cf8', '#22d3ee'],
      },
    },
    series: [
      {
        type: 'heatmap',
        data: hm.matrix,
        emphasis: {
          itemStyle: { shadowBlur: 6, shadowColor: 'rgba(0,0,0,0.4)' },
        },
      },
    ],
  }
})

/* ---- AI 筛选标签分布 ---- */
const aiFilter = computed(() => overview.value?.ai_filter || { available: false, total_hits: 0, tags: [] })
const aiFilterTags = computed(() => aiFilter.value.tags || [])
const activeTagObj = computed(() => {
  if (!aiFilterTags.value.length) return null
  return aiFilterTags.value.find((x) => x.tag === selectedTag.value) || aiFilterTags.value[0]
})

const aiFilterChartOption = computed(() => {
  const tags = aiFilterTags.value.slice(0, 12)
  if (!tags.length) return null
  const reversed = [...tags].reverse()
  return {
    grid: { left: 96, right: 24, top: 12, bottom: 24, containLabel: true },
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    xAxis: { type: 'value', minInterval: 1 },
    yAxis: { type: 'category', data: reversed.map((x) => x.tag) },
    series: [
      {
        type: 'bar',
        name: t('daily.aiFilterHotlist'),
        stack: 'hits',
        data: reversed.map((x) => x.hotlist_count),
        barMaxWidth: 16,
      },
      {
        type: 'bar',
        name: t('daily.aiFilterRss'),
        stack: 'hits',
        data: reversed.map((x) => x.rss_count),
        barMaxWidth: 16,
      },
    ],
    legend: { top: 0, right: 8 },
  }
})

/* ---- 来源格局 ---- */
const sourceDist = computed(() => overview.value?.source_distribution || null)
const sourceChartOption = computed(() => {
  if (!sourceDist.value) return null
  const combined = [
    ...(sourceDist.value.hotlist_platforms || []).map((p) => ({ name: p.name, count: p.count, kind: 'hot' })),
    ...(sourceDist.value.rss_feeds || []).slice(0, 8).map((f) => ({ name: `RSS · ${f.name}`, count: f.count, kind: 'rss' })),
  ]
    .sort((a, b) => b.count - a.count)
    .slice(0, 14)
    .reverse()
  if (!combined.length) return null
  return {
    grid: { left: 100, right: 24, top: 12, bottom: 24, containLabel: true },
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    xAxis: { type: 'value', minInterval: 1 },
    yAxis: { type: 'category', data: combined.map((c) => c.name) },
    series: [
      {
        type: 'bar',
        data: combined.map((c) => c.count),
        barMaxWidth: 16,
      },
    ],
  }
})

/* ---- 异动信号 ---- */
const titleChanges = computed(() => overview.value?.anomalies?.title_changes || [])
const risingFast = computed(() => overview.value?.anomalies?.rising_fast || [])

function exportChart(refObj, suffix) {
  refObj?.exportPng?.(`trendradar-${currentDate.value || 'daily'}-${suffix}.png`)
}

function exportPrimaryCharts() {
  if (tracksChartRef.value) exportChart(tracksChartRef.value, 'tracks')
  else if (sourceChartRef.value) exportChart(sourceChartRef.value, 'sources')
}
</script>

<template>
  <div class="page full daily-page">
    <!-- 顶部工具栏 -->
    <header class="toolbar">
      <div class="title-wrap">
        <h1 class="page-title">{{ t('daily.title') }}</h1>
        <span v-if="overview?.access?.readonly_public" class="badge public-badge">
          {{ t('daily.publicBadge') }}
        </span>
      </div>

      <div class="toolbar-controls">
        <!-- 日期切换器 -->
        <div class="date-switcher">
          <button
            class="btn btn-secondary btn-sm"
            type="button"
            :disabled="!prevDate"
            :title="t('daily.prevDay')"
            @click="goToDate(prevDate)"
          >
            ←
          </button>
          <select
            class="select mono-num"
            :value="currentDate"
            aria-label="select date"
            @change="goToDate($event.target.value)"
          >
            <option v-for="d in dates" :key="d" :value="d">{{ d }}</option>
            <option v-if="currentDate && !dates.includes(currentDate)" :value="currentDate">
              {{ currentDate }}
            </option>
          </select>
          <button
            class="btn btn-secondary btn-sm"
            type="button"
            :disabled="!nextDate"
            :title="t('daily.nextDay')"
            @click="goToDate(nextDate)"
          >
            →
          </button>
        </div>

        <!-- 采集健康角标 -->
        <button
          v-if="health"
          class="btn btn-secondary btn-sm health-pill"
          type="button"
          @click="healthExpanded = !healthExpanded"
        >
          <span class="dot" :style="{ background: healthDotColor }"></span>
          <span>{{ t('daily.healthLabel') }}</span>
          <span class="mono-num">{{ healthPct }}%</span>
          <span v-if="degradedSources.length" class="degraded-tag">
            {{ t('daily.healthDegraded', { n: degradedSources.length }) }}
          </span>
        </button>

        <!-- 导出 PNG -->
        <button
          v-if="overview"
          class="btn btn-secondary btn-sm"
          type="button"
          @click="exportPrimaryCharts"
        >
          ↓ {{ t('daily.exportAllPng') }}
        </button>
      </div>
    </header>

    <!-- 采集健康折叠详情 -->
    <section v-if="healthExpanded && health" class="card health-drawer">
      <div class="section-head">
        <h2>{{ t('daily.healthPanelTitle') }}</h2>
        <button class="btn btn-secondary btn-sm" type="button" @click="healthExpanded = false">
          {{ t('common.close') }}
        </button>
      </div>
      <div class="health-summary-row">
        <div class="health-stat">
          <span class="micro-label">{{ t('daily.healthHotlist') }}</span>
          <span class="mono-num">
            {{ Math.round((health.hotlist.success_rate ?? 1) * 1000) / 10 }}% ·
            {{ t('daily.healthRounds', { n: health.hotlist.crawl_rounds }) }}
          </span>
        </div>
        <div class="health-stat">
          <span class="micro-label">{{ t('daily.healthRss') }}</span>
          <span class="mono-num">
            {{ Math.round((health.rss.success_rate ?? 1) * 1000) / 10 }}% ·
            {{ t('daily.healthRounds', { n: health.rss.crawl_rounds }) }}
          </span>
        </div>
      </div>
      <div v-if="degradedSources.length" class="degraded-box">
        <p class="degraded-title">{{ t('daily.healthDegradedList') }}</p>
        <ul class="degraded-list">
          <li v-for="s in degradedSources" :key="`${s.source_type}-${s.id}`" class="degraded-item">
            <span class="badge kind-badge">{{ s.source_type === 'rss' ? 'RSS' : t('daily.aiFilterHotlist') }}</span>
            <strong>{{ s.name }}</strong>
            <span class="mono-num fail-ratio">
              {{ t('daily.healthFailedCount', { failed: s.failed, total: s.total }) }}
            </span>
            <span v-if="s.last_error" class="err-msg">{{ s.last_error }}</span>
          </li>
        </ul>
      </div>
      <p v-else class="muted">{{ t('daily.healthAllOk') }}</p>
    </section>

    <div v-if="loading" class="loading">{{ t('common.loading') }}</div>

    <EmptyState
      v-else-if="errorState || !overview"
      :text="t('daily.noData')"
      :hint="t('daily.noDataHint')"
    />

    <template v-else>
      <!-- 板块 1A：全景 KPI -->
      <section class="kpis">
        <div class="card kpi">
          <p class="micro-label">{{ t('daily.kpiPlatforms') }}</p>
          <p class="value mono-num">{{ overview.summary.platform_count }}</p>
          <p class="sub mono-num">{{ overview.summary.raw_hotlist_count }} {{ t('dashboard.items') }}</p>
        </div>
        <div class="card kpi">
          <p class="micro-label">{{ t('daily.kpiRssFeeds') }}</p>
          <p class="value mono-num">{{ overview.summary.rss_feed_count }}</p>
          <p class="sub mono-num">{{ overview.summary.rss_item_count }} {{ t('dashboard.items') }}</p>
        </div>
        <div class="card kpi">
          <p class="micro-label">{{ t('daily.kpiEvents') }}</p>
          <p class="value mono-num">{{ overview.summary.event_count }}</p>
          <p class="sub">{{ t('daily.kpiMultiEvents', { n: overview.summary.multi_platform_event_count }) }}</p>
        </div>
        <div class="card kpi">
          <p class="micro-label">{{ t('daily.kpiAiFiltered') }}</p>
          <p class="value mono-num">{{ overview.summary.ai_filtered_count }}</p>
          <p class="sub mono-num">{{ aiFilterTags.length }} tags</p>
        </div>
        <div class="card kpi">
          <p class="micro-label">{{ t('daily.kpiCrawls') }}</p>
          <p class="value mono-num">{{ overview.summary.crawl_rounds }}</p>
          <p class="sub mono-num">RSS {{ overview.summary.rss_crawl_rounds }}</p>
        </div>
        <div class="card kpi">
          <p class="micro-label">{{ t('daily.kpiTimeSpan') }}</p>
          <p class="value mono-num span-val">
            {{ hhmm(overview.summary.time_span?.start) || '—' }}–{{ hhmm(overview.summary.time_span?.end) || '—' }}
          </p>
          <p class="sub mono-num">{{ overview.date }}</p>
        </div>
      </section>

      <!-- 板块 1B：AI 深度分析 5 板块（或旧报告降级 / 等待窗口提示） -->
      <section v-if="activeAnalysis" class="card section ai-container">
        <div class="section-head">
          <div class="ai-head-left">
            <h2>{{ t('daily.aiSectionTitle') }}</h2>
            <AiBadge :model="activeAnalysis.model" :at="activeAnalysis.generated_at" />
          </div>
          <div v-if="periodList.length > 1" class="period-tabs">
            <button
              v-for="p in periodList"
              :key="p.period_key"
              type="button"
              class="pill-btn"
              :class="{ active: p.period_key === activeAnalysis.period_key }"
              @click="activePeriodKey = p.period_key"
            >
              {{ p.period_name || p.period_key }}
            </button>
          </div>
        </div>
        <p v-if="activeAnalysis.stats" class="ai-meta mono-num">
          {{
            t('daily.aiAnalyzedMeta', {
              total: activeAnalysis.stats.total_news,
              analyzed: activeAnalysis.stats.analyzed_news,
            })
          }}
        </p>
        <div class="ai-grid">
          <article v-for="sec in aiSections" :key="sec.key" class="ai-card">
            <h3>{{ sec.title }}</h3>
            <p class="ai-text">{{ sec.content }}</p>
          </article>
        </div>
        <div
          v-if="activeAnalysis.standalone_summaries && Object.keys(activeAnalysis.standalone_summaries).length"
          class="standalone-block"
        >
          <h3>{{ t('daily.aiStandalone') }}</h3>
          <div class="standalone-grid">
            <div v-for="(txt, sid) in activeAnalysis.standalone_summaries" :key="sid" class="ai-card">
              <span class="micro-label">{{ sid }}</span>
              <p class="ai-text">{{ txt }}</p>
            </div>
          </div>
        </div>
      </section>

      <section v-else-if="legacyReport.available" class="card section legacy-banner">
        <div>
          <h2>{{ t('daily.aiLegacyTitle') }}</h2>
          <p class="muted">{{ t('daily.aiLegacyDesc') }}</p>
        </div>
        <div class="legacy-actions">
          <button class="btn btn-primary btn-sm" type="button" @click="openLegacyPreview">
            {{ t('daily.aiOpenLegacy') }}
          </button>
          <button class="btn btn-secondary btn-sm" type="button" @click="downloadLegacyReport">
            {{ t('daily.aiDownloadLegacy') }}
          </button>
        </div>
      </section>

      <section v-else class="card section pending-banner">
        <h2>{{ t('daily.aiPendingTitle') }}</h2>
        <p class="muted">{{ t('daily.aiPendingDesc') }}</p>
      </section>

      <!-- 板块 2：跨平台同题事件榜 -->
      <section class="card section">
        <div class="section-head">
          <h2>{{ t('daily.eventsTitle') }}</h2>
          <div class="filter-group">
            <button
              type="button"
              class="pill-btn"
              :class="{ active: eventFilter === 'all' }"
              @click="eventFilter = 'all'"
            >
              {{ t('daily.eventsAll') }} ({{ overview.events.length }})
            </button>
            <button
              type="button"
              class="pill-btn"
              :class="{ active: eventFilter === 'multi' }"
              @click="eventFilter = 'multi'"
            >
              {{ t('daily.eventsMultiOnly') }}
            </button>
          </div>
        </div>

        <p v-if="!filteredEvents.length" class="muted">{{ t('daily.eventsEmpty') }}</p>
        <div v-else class="event-list">
          <div
            v-for="(ev, idx) in filteredEvents"
            :key="`${ev.event_id}-${idx}`"
            class="event-row"
            role="button"
            tabindex="0"
            @click="openEventDrawer(ev)"
            @keydown.enter="openEventDrawer(ev)"
          >
            <span class="mono-num ev-idx" :class="{ top: idx < 3 }">{{ idx + 1 }}</span>

            <div class="ev-main">
              <div class="ev-title-line">
                <span class="ev-title">{{ ev.title }}</span>
                <a
                  v-if="ev.url"
                  class="ext-link"
                  :href="ev.url"
                  target="_blank"
                  rel="noopener noreferrer"
                  @click.stop
                >
                  {{ t('daily.sourceLink') }} ↗
                </a>
              </div>
              <div class="ev-badges">
                <span v-if="ev.is_multi_platform" class="badge multi-badge">
                  {{ t('daily.eventsPlatforms', { n: ev.platform_count }) }}
                </span>
                <span v-for="p in ev.platforms" :key="p.id" class="badge plat-badge">
                  {{ p.name }} <span class="mono-num">#{{ p.best_rank }}</span>
                </span>
                <span v-for="tg in ev.ai_tags" :key="tg.tag" class="badge tag-badge">
                  {{ tg.tag }}
                  <span v-if="tg.relevance_score" class="mono-num">{{ Math.round(tg.relevance_score * 100) }}%</span>
                </span>
                <span v-if="ev.title_change_count" class="badge warn-badge">
                  {{ t('daily.eventsTitleChanged', { n: ev.title_change_count }) }}
                </span>
              </div>
            </div>

            <div class="ev-metrics mono-num">
              <span class="best-rank">{{ t('daily.eventsBestRank', { rank: ev.best_rank }) }}</span>
              <span class="dur">{{ t('daily.eventsDuration', { dur: fmtDuration(ev.duration_minutes) }) }}</span>
            </div>

            <!-- 迷你趋势线（保留脱榜断点） -->
            <svg
              v-if="ev.sparkline && ev.sparkline.length >= 2"
              class="sparkline"
              width="96"
              height="28"
              viewBox="0 0 96 28"
              aria-hidden="true"
            >
              <polyline
                v-for="(seg, sIdx) in buildSparklinePaths(ev.sparkline)"
                :key="sIdx"
                :points="seg"
                fill="none"
                stroke="var(--chart-1)"
                stroke-width="1.6"
                stroke-linecap="round"
                stroke-linejoin="round"
              />
            </svg>
          </div>
        </div>
      </section>

      <!-- 板块 3：24 小时热度节奏与冲榜轨迹 -->
      <section class="two-col section-grid">
        <div class="card section">
          <div class="section-head">
            <h2>{{ t('daily.topTracksTitle') }}</h2>
            <button
              v-if="topTracksOption"
              class="btn btn-secondary btn-sm"
              type="button"
              @click="exportChart(tracksChartRef, 'top-tracks')"
            >
              {{ t('daily.exportPng') }}
            </button>
          </div>
          <TrendChart v-if="topTracksOption" ref="tracksChartRef" :option="topTracksOption" :height="320" />
          <p v-else class="muted">{{ t('daily.noTimeline') }}</p>
        </div>

        <div class="card section">
          <div class="section-head">
            <h2>{{ t('daily.heatmapTitle') }}</h2>
            <button
              v-if="heatmapOption"
              class="btn btn-secondary btn-sm"
              type="button"
              @click="exportChart(heatmapChartRef, 'heatmap')"
            >
              {{ t('daily.exportPng') }}
            </button>
          </div>
          <TrendChart v-if="heatmapOption" ref="heatmapChartRef" :option="heatmapOption" :height="320" />
          <p v-else class="muted">{{ t('daily.noTimeline') }}</p>
        </div>
      </section>

      <!-- 板块 4：AI 筛选重点主题分布 -->
      <section class="card section">
        <div class="section-head">
          <h2>{{ t('daily.aiFilterTitle') }}</h2>
          <button
            v-if="aiFilterChartOption"
            class="btn btn-secondary btn-sm"
            type="button"
            @click="exportChart(aiFilterChartRef, 'ai-filter')"
          >
            {{ t('daily.exportPng') }}
          </button>
        </div>

        <p v-if="!aiFilterTags.length" class="muted">{{ t('daily.aiFilterEmpty') }}</p>
        <div v-else class="ai-filter-layout">
          <div class="ai-filter-left">
            <TrendChart
              v-if="aiFilterChartOption"
              ref="aiFilterChartRef"
              :option="aiFilterChartOption"
              :height="280"
            />
            <div class="tag-pills">
              <button
                v-for="tg in aiFilterTags"
                :key="tg.tag"
                type="button"
                class="pill-btn"
                :class="{ active: activeTagObj?.tag === tg.tag }"
                @click="selectedTag = tg.tag"
              >
                <span>{{ tg.tag }}</span>
                <span class="mono-num pill-count">{{ tg.hit_count }}</span>
              </button>
            </div>
          </div>

          <div v-if="activeTagObj" class="ai-filter-right">
            <div class="tag-header">
              <h3>{{ activeTagObj.tag }}</h3>
              <span class="mono-num muted">
                {{ t('daily.aiFilterHits', { n: activeTagObj.hit_count }) }} ·
                {{ t('daily.aiFilterRelevance', { pct: Math.round((activeTagObj.avg_relevance || 0) * 100) }) }}
              </span>
            </div>
            <ul class="tag-item-list">
              <li v-for="it in activeTagObj.items.slice(0, 15)" :key="`${it.source_type}-${it.id}`" class="tag-item">
                <span class="badge kind-badge">
                  {{ it.source_type === 'rss' ? t('daily.aiFilterRss') : t('daily.aiFilterHotlist') }}
                </span>
                <span class="plat-mini">{{ it.platform_name }}</span>
                <a
                  v-if="it.url"
                  class="tag-item-title"
                  :href="it.url"
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {{ it.title }}
                </a>
                <span v-else class="tag-item-title">{{ it.title }}</span>
                <span class="mono-num rel-score">{{ Math.round((it.relevance_score || 0) * 100) }}%</span>
              </li>
            </ul>
          </div>
        </div>
      </section>

      <!-- 板块 5：来源格局与关键词共现 -->
      <section class="two-col section-grid">
        <div class="card section">
          <div class="section-head">
            <h2>{{ t('daily.platformContrib') }}</h2>
            <button
              v-if="sourceChartOption"
              class="btn btn-secondary btn-sm"
              type="button"
              @click="exportChart(sourceChartRef, 'sources')"
            >
              {{ t('daily.exportPng') }}
            </button>
          </div>
          <div v-if="sourceDist" class="ratio-wrap">
            <p class="mono-num ratio-text">
              {{
                t('daily.hotVsRss', {
                  hot: sourceDist.hotlist_total,
                  hotPct: Math.round((sourceDist.hotlist_ratio || 0) * 100),
                  rss: sourceDist.rss_total,
                  rssPct: Math.round((sourceDist.rss_ratio || 0) * 100),
                })
              }}
            </p>
            <div class="ratio-bar" aria-hidden="true">
              <span class="ratio-hot" :style="{ width: `${(sourceDist.hotlist_ratio || 0) * 100}%` }"></span>
              <span class="ratio-rss" :style="{ width: `${(sourceDist.rss_ratio || 0) * 100}%` }"></span>
            </div>
          </div>
          <TrendChart v-if="sourceChartOption" ref="sourceChartRef" :option="sourceChartOption" :height="300" />
        </div>

        <div class="card section">
          <h2>{{ t('daily.cooccurrenceTitle') }}</h2>
          <p v-if="!sourceDist?.keyword_cooccurrence?.length" class="muted">{{ t('daily.cooccurrenceEmpty') }}</p>
          <ul v-else class="cooc-list">
            <li v-for="(pair, idx) in sourceDist.keyword_cooccurrence" :key="idx" class="cooc-item">
              <div class="cooc-head">
                <span class="cooc-pair">{{ pair.keyword1 }} × {{ pair.keyword2 }}</span>
                <span class="mono-num cooc-count">{{ pair.count }}</span>
              </div>
              <p v-if="pair.sample_titles?.length" class="cooc-sample">{{ pair.sample_titles[0] }}</p>
            </li>
          </ul>
        </div>
      </section>

      <!-- 板块 6：异动信号区 -->
      <section class="two-col section-grid">
        <div class="card section">
          <h2>{{ t('daily.titleChangesTitle') }}</h2>
          <p v-if="!titleChanges.length" class="muted">{{ t('daily.titleChangesEmpty') }}</p>
          <ul v-else class="anomaly-list">
            <li
              v-for="tc in titleChanges.slice(0, 15)"
              :key="tc.id"
              class="anomaly-row"
              role="button"
              tabindex="0"
              @click="openNewsIdDrawer(tc.news_item_id, tc.new_title)"
              @keydown.enter="openNewsIdDrawer(tc.news_item_id, tc.new_title)"
            >
              <div class="anomaly-meta">
                <span class="badge plat-badge">{{ tc.platform_name }}</span>
                <span class="mono-num time-txt">{{ tc.changed_at }}</span>
              </div>
              <p class="old-title">{{ tc.old_title }}</p>
              <p class="new-title">→ {{ tc.new_title }}</p>
            </li>
          </ul>
        </div>

        <div class="card section">
          <h2>{{ t('daily.risingTitle') }}</h2>
          <p v-if="!risingFast.length" class="muted">{{ t('daily.risingEmpty') }}</p>
          <ul v-else class="anomaly-list">
            <li
              v-for="r in risingFast"
              :key="`${r.platform_id}-${r.news_id}`"
              class="anomaly-row"
              role="button"
              tabindex="0"
              @click="openNewsIdDrawer(r.news_id, r.title)"
              @keydown.enter="openNewsIdDrawer(r.news_id, r.title)"
            >
              <div class="anomaly-meta">
                <span class="badge plat-badge">{{ r.platform_name }}</span>
                <span class="mono-num jump-badge">
                  ▲ {{ r.rank_jump > 0 ? t('daily.risingJump', { n: r.rank_jump }) : t('daily.risingNew') }}
                </span>
                <span class="mono-num time-txt">
                  #{{ r.best_rank }} · {{ hhmm(r.first_seen) }}
                </span>
              </div>
              <p class="new-title">{{ r.title }}</p>
            </li>
          </ul>
        </div>
      </section>
    </template>

    <!-- 排名轨迹抽屉 -->
    <RankHistoryDrawer
      :open="drawer.open"
      :item="drawer.item"
      :date="currentDate"
      @close="drawer.open = false"
    />

    <!-- 旧静态报告安全 Blob 预览弹层 -->
    <Teleport to="body">
      <div v-if="legacyModal.open" class="modal-mask" @click.self="closeLegacyPreview">
        <div class="modal-box" role="dialog" aria-modal="true">
          <div class="modal-head">
            <h3>{{ t('daily.legacyPreviewTitle') }} · {{ currentDate }}</h3>
            <div class="modal-actions">
              <button class="btn btn-secondary btn-sm" type="button" @click="downloadLegacyReport">
                {{ t('daily.aiDownloadLegacy') }}
              </button>
              <button class="btn btn-secondary btn-sm" type="button" @click="closeLegacyPreview">
                {{ t('common.close') }}
              </button>
            </div>
          </div>
          <p v-if="legacyModal.loading" class="loading">{{ t('common.loading') }}</p>
          <iframe
            v-else-if="legacyModal.blobUrl"
            :src="legacyModal.blobUrl"
            sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox"
            class="legacy-frame"
            :title="`legacy report ${currentDate}`"
          ></iframe>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.full {
  max-width: none;
}

.daily-page {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}

.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  flex-wrap: wrap;
}

.title-wrap {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
}

.page-title {
  font-size: var(--text-xl);
}

.public-badge {
  border: 1px solid var(--sem-info);
  color: var(--sem-info);
}

.toolbar-controls {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  flex-wrap: wrap;
}

.date-switcher {
  display: flex;
  align-items: center;
  gap: var(--sp-1);
}

.health-pill {
  gap: var(--sp-2);
}

.degraded-tag {
  color: var(--sem-warn);
  font-size: var(--text-xs);
}

/* 健康面板 */
.health-drawer {
  border-color: var(--border-strong);
}

.health-summary-row {
  display: flex;
  gap: var(--sp-6);
  flex-wrap: wrap;
  margin-bottom: var(--sp-3);
}

.health-stat {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.degraded-box {
  border-top: 1px solid var(--border-subtle);
  padding-top: var(--sp-3);
}

.degraded-title {
  margin: 0 0 var(--sp-2);
  font-size: var(--text-xs);
  color: var(--sem-warn);
}

.degraded-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}

.degraded-item {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  flex-wrap: wrap;
  font-size: var(--text-sm);
}

.fail-ratio {
  color: var(--sem-neg);
  font-size: var(--text-xs);
}

.err-msg {
  color: var(--text-secondary);
  font-size: var(--text-xs);
}

/* KPI */
.kpis {
  display: grid;
  grid-template-columns: repeat(6, 1fr);
  gap: var(--sp-3);
}

@media (max-width: 1279px) {
  .kpis {
    grid-template-columns: repeat(3, 1fr);
  }
}

@media (max-width: 767px) {
  .kpis {
    grid-template-columns: repeat(2, 1fr);
  }
}

.kpi .value {
  font-size: var(--text-2xl);
  margin: var(--sp-1) 0;
  line-height: 1.2;
}

.kpi .span-val {
  font-size: var(--text-lg);
  padding-top: 6px;
}

.kpi .sub {
  margin: 0;
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

/* 通用 section */
.section h2 {
  font-size: var(--text-lg);
}

.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  margin-bottom: var(--sp-3);
  flex-wrap: wrap;
}

/* AI 分析区（10 §9 可信度协议：左缘 2px --sem-info） */
.ai-container {
  border-left: 2px solid var(--sem-info);
}

.ai-head-left {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  flex-wrap: wrap;
}

.ai-meta {
  margin: 0 0 var(--sp-3);
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.period-tabs,
.filter-group {
  display: flex;
  gap: var(--sp-2);
  flex-wrap: wrap;
}

.pill-btn {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-1);
  padding: 4px 12px;
  min-height: 32px;
  border-radius: var(--radius-pill);
  border: 1px solid var(--border-subtle);
  background: transparent;
  color: var(--text-secondary);
  font-size: var(--text-xs);
  transition: border-color 150ms ease-out, color 150ms ease-out, background 150ms ease-out;
}

.pill-btn:hover {
  border-color: var(--accent);
  color: var(--text-primary);
}

.pill-btn.active {
  background: var(--accent);
  border-color: var(--accent);
  color: #fff;
}

.ai-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
  gap: var(--sp-3);
}

.ai-card {
  background: var(--bg-raised);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-ctrl);
  padding: var(--sp-3);
}

.ai-card h3 {
  font-size: var(--text-sm);
  color: var(--text-primary);
  margin-bottom: var(--sp-2);
}

.ai-text {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--text-secondary);
  white-space: pre-line;
  line-height: 1.65;
}

.standalone-block {
  margin-top: var(--sp-4);
}

.standalone-block h3 {
  font-size: var(--text-sm);
  margin-bottom: var(--sp-2);
}

.standalone-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: var(--sp-3);
}

.legacy-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-4);
  flex-wrap: wrap;
  border-left: 2px solid var(--sem-warn);
}

.legacy-actions {
  display: flex;
  gap: var(--sp-2);
  flex-wrap: wrap;
}

.pending-banner {
  border-left: 2px solid var(--border-strong);
}

/* 事件榜 */
.event-list {
  display: flex;
  flex-direction: column;
}

.event-row {
  display: grid;
  grid-template-columns: 28px minmax(0, 1fr) auto 96px;
  align-items: center;
  gap: var(--sp-3);
  padding: var(--sp-3) var(--sp-2);
  border-bottom: 1px solid var(--border-subtle);
  cursor: pointer;
  border-radius: var(--radius-ctrl);
  transition: background 150ms ease-out;
}

.event-row:hover {
  background: var(--bg-raised);
}

@media (max-width: 767px) {
  .event-row {
    grid-template-columns: 24px minmax(0, 1fr);
  }
  .ev-metrics,
  .sparkline {
    display: none;
  }
}

.ev-idx {
  font-size: var(--text-sm);
  color: var(--text-muted);
  text-align: center;
}

.ev-idx.top {
  color: var(--sem-warn);
  font-weight: 700;
}

.ev-main {
  min-width: 0;
}

.ev-title-line {
  display: flex;
  align-items: baseline;
  gap: var(--sp-2);
  flex-wrap: wrap;
}

.ev-title {
  font-size: var(--text-base);
  color: var(--text-primary);
  font-weight: 500;
}

.ext-link {
  font-size: var(--text-xs);
  flex: none;
}

.ev-badges {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-1);
  margin-top: var(--sp-1);
}

.multi-badge {
  background: rgba(99, 102, 241, 0.18);
  color: var(--accent-hover);
}

.plat-badge {
  background: var(--bg-raised);
  border: 1px solid var(--border-subtle);
  color: var(--text-secondary);
}

.tag-badge {
  border: 1px solid var(--sem-info);
  color: var(--sem-info);
  gap: 4px;
}

.warn-badge {
  border: 1px solid var(--sem-warn);
  color: var(--sem-warn);
}

.kind-badge {
  background: var(--bg-raised);
  border: 1px solid var(--border-strong);
  color: var(--text-secondary);
}

.ev-metrics {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  font-size: var(--text-xs);
  color: var(--text-secondary);
  white-space: nowrap;
}

.best-rank {
  color: var(--text-primary);
  font-weight: 600;
}

.sparkline {
  flex: none;
}

/* 两栏图网格 */
.two-col {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--sp-4);
}

@media (max-width: 1023px) {
  .two-col {
    grid-template-columns: 1fr;
  }
}

/* AI 筛选分布 */
.ai-filter-layout {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--sp-4);
}

@media (max-width: 1023px) {
  .ai-filter-layout {
    grid-template-columns: 1fr;
  }
}

.tag-pills {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-2);
  margin-top: var(--sp-3);
}

.pill-count {
  opacity: 0.8;
}

.tag-header {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--sp-2);
  margin-bottom: var(--sp-2);
}

.tag-header h3 {
  font-size: var(--text-base);
}

.tag-item-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}

.tag-item {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  padding: var(--sp-1) 0;
  border-bottom: 1px dashed var(--border-subtle);
  font-size: var(--text-sm);
}

.plat-mini {
  font-size: var(--text-xs);
  color: var(--text-secondary);
  flex: none;
}

.tag-item-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.rel-score {
  font-size: var(--text-xs);
  color: var(--sem-info);
  flex: none;
}

/* 来源占比 & 共现 */
.ratio-wrap {
  margin-bottom: var(--sp-3);
}

.ratio-text {
  margin: 0 0 var(--sp-1);
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.ratio-bar {
  display: flex;
  height: 8px;
  border-radius: var(--radius-pill);
  overflow: hidden;
  background: var(--bg-raised);
}

.ratio-hot {
  background: var(--chart-1);
}

.ratio-rss {
  background: var(--chart-2);
}

.cooc-list,
.anomaly-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}

.cooc-item {
  padding: var(--sp-2) 0;
  border-bottom: 1px solid var(--border-subtle);
}

.cooc-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: var(--sp-2);
}

.cooc-pair {
  font-size: var(--text-sm);
  font-weight: 500;
}

.cooc-count {
  font-size: var(--text-xs);
  color: var(--accent-hover);
}

.cooc-sample {
  margin: 2px 0 0;
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

/* 异动信号 */
.anomaly-row {
  padding: var(--sp-2);
  border-bottom: 1px solid var(--border-subtle);
  border-radius: var(--radius-ctrl);
  cursor: pointer;
  transition: background 150ms ease-out;
}

.anomaly-row:hover {
  background: var(--bg-raised);
}

.anomaly-meta {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  flex-wrap: wrap;
  margin-bottom: 4px;
}

.time-txt {
  font-size: var(--text-xs);
  color: var(--text-muted);
}

.jump-badge {
  font-size: var(--text-xs);
  color: var(--sem-crit);
  font-weight: 600;
}

.old-title {
  margin: 0;
  font-size: var(--text-xs);
  color: var(--text-muted);
  text-decoration: line-through;
}

.new-title {
  margin: 2px 0 0;
  font-size: var(--text-sm);
  color: var(--text-primary);
}

/* 旧静态报告弹窗 */
.modal-mask {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.55);
  z-index: 70;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: var(--sp-4);
}

.modal-box {
  width: min(1040px, 96vw);
  height: min(85vh, 860px);
  background: var(--bg-raised);
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-card);
  box-shadow: var(--shadow-overlay);
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.modal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  padding: var(--sp-3) var(--sp-4);
  border-bottom: 1px solid var(--border-subtle);
}

.modal-actions {
  display: flex;
  gap: var(--sp-2);
}

.legacy-frame {
  flex: 1;
  width: 100%;
  border: none;
  background: #fff;
}

.muted {
  color: var(--text-muted);
  font-size: var(--text-sm);
  margin: 0;
}

.loading {
  padding: var(--sp-12);
  text-align: center;
  color: var(--text-secondary);
}
</style>
