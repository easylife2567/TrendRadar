import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { authState, clearStoredApiKey, getStoredApiKey, setPublicReadonlyMode } from '../src/api/client'
import { useI18n } from '../src/composables/useI18n'
import AdminKeyGate from '../src/components/AdminKeyGate.vue'
import DailyView from '../src/views/DailyView.vue'

function makeRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', redirect: '/daily' },
      { path: '/daily/:date?', component: DailyView },
    ],
  })
}

const sampleOverview = {
  date: '2026-12-24',
  summary: {
    date: '2026-12-24',
    platform_count: 8,
    rss_feed_count: 3,
    raw_hotlist_count: 160,
    rss_item_count: 25,
    event_count: 42,
    multi_platform_event_count: 6,
    ai_filtered_count: 12,
    crawl_rounds: 16,
    rss_crawl_rounds: 8,
    title_change_count: 1,
    time_span: { start: '00-15', end: '16-45' },
  },
  source_health: {
    overall_success_rate: 0.91,
    total_checks: 100,
    failed_checks: 9,
    hotlist: { crawl_rounds: 16, success_rate: 0.96, sources: [] },
    rss: { crawl_rounds: 8, success_rate: 0.72, sources: [] },
    degraded_sources: [
      {
        source_type: 'rss',
        id: 'yahoo-fin',
        name: '雅虎财经',
        success: 0,
        failed: 8,
        total: 8,
        success_rate: 0,
        last_error: 'HTTP 429 Too Many Requests',
      },
    ],
  },
  events: [
    {
      event_id: 1,
      title: '人工智能大模型开源生态迎来新突破',
      url: 'https://example.com/1',
      representative_platform: 'weibo',
      representative_platform_name: '微博',
      platforms: [
        { id: 'weibo', name: '微博', best_rank: 1, news_id: 1, url: 'https://example.com/1' },
        { id: 'zhihu', name: '知乎', best_rank: 2, news_id: 2, url: 'https://example.com/2' },
      ],
      platform_count: 2,
      is_multi_platform: true,
      best_rank: 1,
      avg_rank: 1.5,
      appearance_count: 5,
      aggregate_weight: 28.4,
      first_seen: '08-00',
      last_seen: '14-00',
      duration_minutes: 360,
      ai_tags: [{ tag: 'AI/大模型', relevance_score: 0.95, priority: 1 }],
      max_relevance: 0.95,
      title_change_count: 1,
      sparkline: [5, null, 1],
    },
    {
      event_id: 3,
      title: '新能源固态电池量产提速',
      url: 'https://example.com/3',
      representative_platform: 'weibo',
      representative_platform_name: '微博',
      platforms: [{ id: 'weibo', name: '微博', best_rank: 3, news_id: 3, url: 'https://example.com/3' }],
      platform_count: 1,
      is_multi_platform: false,
      best_rank: 3,
      avg_rank: 3,
      appearance_count: 2,
      aggregate_weight: 10.2,
      first_seen: '10-00',
      last_seen: '14-00',
      duration_minutes: 240,
      ai_tags: [],
      max_relevance: 0,
      title_change_count: 0,
      sparkline: [18, 3],
    },
  ],
  timeline: {
    crawl_times: ['08-00', '10-00', '14-00'],
    top_tracks: [{ news_id: 1, title: '人工智能大模型开源生态迎来新突破', platform_id: 'weibo', platform_name: '微博', best_rank: 1, ranks: [5, null, 1] }],
    heatmap: { hours: ['08:00', '10:00'], platforms: [{ id: 'weibo', name: '微博' }], matrix: [[0, 0, 5]], max_count: 5 },
  },
  ai_filter: {
    available: true,
    total_hits: 2,
    tags: [
      {
        id: 1,
        tag: 'AI/大模型',
        priority: 1,
        hit_count: 2,
        hotlist_count: 1,
        rss_count: 1,
        avg_relevance: 0.92,
        items: [
          {
            id: 1,
            source_type: 'hotlist',
            title: '人工智能大模型开源生态迎来新突破',
            platform_id: 'weibo',
            platform_name: '微博',
            url: 'https://example.com/1',
            relevance_score: 0.95,
          },
        ],
      },
    ],
  },
  source_distribution: {
    hotlist_total: 160,
    rss_total: 25,
    hotlist_ratio: 0.8649,
    rss_ratio: 0.1351,
    hotlist_platforms: [{ id: 'weibo', name: '微博', count: 80 }],
    rss_feeds: [{ id: 'hn', name: 'Hacker News', count: 25 }],
    keyword_cooccurrence: [{ keyword1: '人工智能', keyword2: '大模型', count: 6, sample_titles: ['人工智能大模型开源生态迎来新突破'] }],
  },
  anomalies: {
    title_changes: [
      {
        id: 1,
        news_item_id: 1,
        platform_id: 'weibo',
        platform_name: '微博',
        old_title: '人工智能开源模型发布',
        new_title: '人工智能大模型开源生态迎来新突破',
        changed_at: '2026-12-24 10:15:00',
      },
    ],
    rising_fast: [
      {
        news_id: 3,
        title: '新能源固态电池量产提速',
        platform_id: 'weibo',
        platform_name: '微博',
        first_rank: 18,
        best_rank: 3,
        rank_jump: 15,
        first_seen: '10-00',
      },
    ],
  },
  ai_analysis: {
    latest_period: 'late_night',
    periods: {
      afternoon_peek: {
        period_key: 'afternoon_peek',
        period_name: '午后速览',
        generated_at: '2026-12-24T15:00:00+08:00',
        model: 'deepseek/deepseek-chat',
        core_trends: '午后核心趋势文本',
        sentiment_controversy: '午后争议',
        signals: '',
        rss_insights: '',
        outlook_strategy: '',
        stats: { total_news: 50, analyzed_news: 30 },
      },
      late_night: {
        period_key: 'late_night',
        period_name: '晚间汇总',
        generated_at: '2026-12-24T22:00:00+08:00',
        model: 'deepseek/deepseek-chat',
        core_trends: '晚间核心趋势文本',
        sentiment_controversy: '晚间争议',
        signals: '晚间弱信号',
        rss_insights: '晚间 RSS',
        outlook_strategy: '晚间建议',
        stats: { total_news: 80, analyzed_news: 50 },
      },
    },
    latest: {
      period_key: 'late_night',
      period_name: '晚间汇总',
      generated_at: '2026-12-24T22:00:00+08:00',
      model: 'deepseek/deepseek-chat',
      core_trends: '晚间核心趋势文本',
      sentiment_controversy: '晚间争议',
      signals: '晚间弱信号',
      rss_insights: '晚间 RSS',
      outlook_strategy: '晚间建议',
      stats: { total_news: 80, analyzed_news: 50 },
    },
  },
  legacy_report: { available: false, url: null, download_url: null, filename: null },
  access: { public_access_mode: 'public_daily', readonly_public: true },
}

describe('DailyView panorama page', () => {
  beforeEach(() => {
    useI18n().setLocale('zh-CN')
    setPublicReadonlyMode(false)
    clearStoredApiKey()
    global.fetch = vi.fn((url) => {
      const target = String(url)
      if (target.includes('/api/system/dates')) {
        return Promise.resolve(
          new Response(JSON.stringify({ success: true, data: ['2026-12-24', '2026-12-23'] }), {
            status: 200,
            headers: { 'content-type': 'application/json' },
          }),
        )
      }
      if (target.includes('/api/daily/')) {
        return Promise.resolve(
          new Response(JSON.stringify({ success: true, data: sampleOverview }), {
            status: 200,
            headers: { 'content-type': 'application/json' },
          }),
        )
      }
      return Promise.resolve(new Response(JSON.stringify({ success: true, data: {} }), { status: 200 }))
    })
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('renders KPIs, AI analysis periods, cross-platform events, degraded 429 health, and anomalies', async () => {
    const router = makeRouter()
    await router.push('/daily')
    await router.isReady()

    const wrapper = mount(DailyView, {
      global: {
        plugins: [router],
        stubs: { TrendChart: { template: '<div class="chart-stub"></div>' } },
      },
    })
    await flushPromises()

    expect(authState.readonlyPublic).toBe(true)
    expect(wrapper.text()).toContain('晚间核心趋势文本')
    expect(wrapper.text()).toContain('人工智能大模型开源生态迎来新突破')
    expect(wrapper.text()).toContain('人工智能 × 大模型')
    expect(wrapper.text()).toContain('人工智能开源模型发布')

    // 切换午后窗口
    const afternoonBtn = wrapper.findAll('button').find((b) => b.text().includes('午后速览'))
    await afternoonBtn.trigger('click')
    expect(wrapper.text()).toContain('午后核心趋势文本')

    // 筛选仅跨平台共振事件
    const multiBtn = wrapper.findAll('button').find((b) => b.text().includes('仅跨平台共振'))
    await multiBtn.trigger('click')
    expect(wrapper.findAll('.event-row')).toHaveLength(1)

    // 展开采集健康面板可见 429 异常源
    const healthBtn = wrapper.find('.health-pill')
    await healthBtn.trigger('click')
    expect(wrapper.text()).toContain('雅虎财经')
    expect(wrapper.text()).toContain('429')
  })

  it('gracefully falls back to legacy static report link when AI JSON is absent', async () => {
    const legacyOverview = {
      ...sampleOverview,
      date: '2026-12-20',
      ai_analysis: null,
      legacy_report: {
        available: true,
        url: '/api/reports/2026-12-20/html',
        download_url: '/api/reports/2026-12-20/download',
        filename: '22-05.html',
      },
    }
    global.fetch = vi.fn((url) => {
      const target = String(url)
      const data = target.includes('/api/system/dates') ? ['2026-12-20'] : legacyOverview
      return Promise.resolve(
        new Response(JSON.stringify({ success: true, data }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        }),
      )
    })

    const router = makeRouter()
    await router.push('/daily/2026-12-20')
    await router.isReady()

    const wrapper = mount(DailyView, {
      global: {
        plugins: [router],
        stubs: { TrendChart: { template: '<div class="chart-stub"></div>' } },
      },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('查看原静态报告')
    expect(wrapper.text()).toContain('下载静态报告')
  })
})

describe('AdminKeyGate component', () => {
  it('stores admin key and emits unlocked', async () => {
    clearStoredApiKey()
    const router = makeRouter()
    await router.push('/daily')
    await router.isReady()

    const wrapper = mount(AdminKeyGate, { global: { plugins: [router] } })
    await wrapper.find('input[type="password"]').setValue('my-admin-key')
    await wrapper.find('form').trigger('submit')

    expect(getStoredApiKey()).toBe('my-admin-key')
    expect(wrapper.emitted('unlocked')).toBeTruthy()
  })
})
