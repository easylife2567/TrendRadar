import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'

import NewsItem from '../src/components/NewsItem.vue'

vi.mock('../src/composables/useI18n', () => ({ useI18n: () => ({ t: (key) => key }) }))

describe('NewsItem', () => {
  it('shows result date and supports keyboard opening', async () => {
    const open = vi.spyOn(window, 'open').mockImplementation(() => null)
    const wrapper = mount(NewsItem, {
      props: {
        item: {
          title: 'AI result',
          platform: 'fixture',
          rank: 1,
          date: '2026-01-02',
          url: 'https://example.com/news',
        },
      },
    })
    expect(wrapper.text()).toContain('2026-01-02')
    expect(wrapper.attributes('role')).toBe('link')
    await wrapper.trigger('keydown.enter')
    expect(open).toHaveBeenCalledWith('https://example.com/news', '_blank', 'noopener,noreferrer')
  })

  it('highlights matches and renders the high-rank metadata branches', () => {
    const wrapper = mount(NewsItem, {
      props: {
        highlight: 'radar',
        item: {
          title: 'TrendRadar radar report',
          platform_name: 'Fixture News',
          rank: 5,
          avg_rank: 6.5,
          count: 1,
          timestamp: '2026-01-03T08:30:00+08:00',
        },
      },
    })

    expect(wrapper.find('.rank-num').classes()).toContain('high')
    expect(wrapper.findAll('mark').map((node) => node.text())).toEqual(['Radar', 'radar'])
    expect(wrapper.text()).toContain('Fixture News')
    expect(wrapper.text()).toContain('2026-01-03')
    expect(wrapper.text()).toContain('live.newBadge')
    expect(wrapper.text()).toContain('avg 6.5')
    expect(wrapper.attributes('role')).toBeUndefined()
    expect(wrapper.attributes('tabindex')).toBeUndefined()
  })

  it('uses normal rank styling and still emits for an item without a URL', async () => {
    const wrapper = mount(NewsItem, {
      props: {
        item: {
          title: 'Plain item',
          platform: 'fixture',
          rank: 20,
          count: 2,
        },
      },
    })

    expect(wrapper.find('.rank-num').classes()).toContain('normal')
    await wrapper.trigger('click')
    expect(wrapper.emitted('open')).toEqual([[wrapper.props('item')]])
  })
})
