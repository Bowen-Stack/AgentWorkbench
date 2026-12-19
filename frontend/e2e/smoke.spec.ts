import { expect, test } from '@playwright/test'

test('launch a mission, watch it complete, read the report', async ({ page }) => {
  await page.goto('/')

  // Mission control: fill the goal and launch. Creating a task starts it automatically.
  await page.getByPlaceholder(/研究目标/).fill('E2E smoke：调研 2026 年 LLM Agent 框架趋势')
  await page.getByRole('button', { name: '创建并开始研究任务' }).click()
  await expect(page).toHaveURL(/\/task\/[^/]+$/)

  // Task detail: the scripted mock provider completes in seconds.
  await expect(page.getByRole('link', { name: /查看报告/ })).toBeVisible({ timeout: 60_000 })
  await page.getByRole('link', { name: /查看报告/ }).click()
  await expect(page).toHaveURL(/\/report$/)

  // Report page shows the markdown, task goal and export actions.
  await expect(page.getByRole('heading', { name: '研究结论报告' })).toBeVisible()
  await expect(page.getByText('任务目标')).toBeVisible()
  await expect(page.getByRole('button', { name: '复制 Markdown' })).toBeVisible()
  await expect(page.getByRole('button', { name: '下载 Markdown' })).toBeVisible()
  await expect(page.getByRole('button', { name: '下载轨迹' })).toBeVisible()
  const article = page.locator('article')
  await expect(article.locator('h2').first()).toBeVisible()
  await expect(article).toContainText('报告')

  // Downloading produces a markdown file named after the task.
  const downloadPromise = page.waitForEvent('download')
  await page.getByRole('button', { name: '下载 Markdown' }).click()
  const download = await downloadPromise
  expect(download.suggestedFilename()).toMatch(/-report\.md$/)

  // rail anchors on subpages route back to the home sections.
  await page.getByRole('link', { name: '任务', exact: true }).click()
  await expect(page).toHaveURL(/\/#tasks$/)
  await expect(page.locator('#tasks')).toBeInViewport()
})

test('mobile width exposes an expandable navigation menu', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await expect(page.getByRole('navigation', { name: '主导航' })).toBeHidden()
  const toggle = page.getByRole('button', { name: '打开导航菜单' })
  await expect(toggle).toBeVisible()
  await toggle.click()
  const mobileNav = page.getByRole('navigation', { name: '移动导航' })
  await expect(mobileNav).toBeVisible()
  await expect(mobileNav.getByRole('link', { name: '线网总览' })).toHaveAttribute(
    'href',
    '#network',
  )
  await mobileNav.getByRole('link', { name: '任务' }).click()
  await expect(page).toHaveURL(/#tasks$/)
  await expect(mobileNav).toBeHidden()
})
