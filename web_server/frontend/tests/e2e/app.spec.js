import { expect, test } from '@playwright/test'

test('dashboard renders meaningful data without an error overlay', async ({ page }) => {
  const errors = []
  page.on('console', (message) => message.type() === 'error' && errors.push(message.text()))
  await page.goto('/dashboard')
  await expect(page).toHaveTitle(/TrendRadar/)
  await expect(page.locator('h1')).toBeVisible()
  await expect(page.locator('body')).not.toContainText('Internal Server Error')
  expect(errors).toEqual([])
})

test('administrator key can be stored and explicitly cleared', async ({ page }) => {
  await page.goto('/system')
  const key = page.locator('input[type="password"]')
  await key.fill('e2e-key')
  await key.blur()
  await expect.poll(() => page.evaluate(() => localStorage.getItem('trendradar_api_key'))).toBe('e2e-key')
  await page.getByRole('button', { name: /清除 Key|Clear key/ }).click()
  await expect.poll(() => page.evaluate(() => localStorage.getItem('trendradar_api_key'))).toBeNull()
})

test('report preview uses a sandboxed blob document', async ({ page }) => {
  await page.goto('/reports')
  const frame = page.locator('iframe.report-frame')
  await expect(frame).toBeVisible()
  await expect(frame).toHaveAttribute('src', /^blob:/)
  await expect(frame).toHaveAttribute('sandbox', 'allow-scripts allow-popups allow-popups-to-escape-sandbox')
  await expect(page.getByRole('button', { name: /下载报告|Download report/ })).toBeVisible()
})

test('mobile viewport exposes the bottom navigation', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name !== 'mobile', 'mobile project only')
  await page.goto('/dashboard')
  await expect(page.locator('.mobile-tabbar')).toBeVisible()
  await expect(page.locator('.sidebar')).toBeHidden()
})
